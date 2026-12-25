"""Statikus API-konzisztencia a csomag egészére.

Miért kell ez a teszt?

A ``ui/`` és a ``processing/`` modulok QGIS és Qt nélkül nem importálhatók,
ezért a hagyományos egységtesztek nem futnak le rajtuk.  Így egy elgépelt vagy
elmaradt paraméter csak QGIS-ben, futásidőben derülne ki – például az
``AnalysisTask(..., map_context=...)`` hívás akkor is „működőnek” látszik, ha a
``ui/tasks.py`` konstruktora nem ismeri ezt a kulcsszót.

Ez a teszt ezért **forráskód-szinten** (``ast``, import nélkül) ellenőrzi:

1. minden fájl szintaktikailag értelmezhető;
2. minden csomagon belüli, egyértelműen feloldható hívás csak olyan kulcsszavas
   argumentumot ad át, amelyet a célfüggvény vagy ``__init__`` elfogad;
3. egyik ilyen hívás sem ad több pozicionális argumentumot a lehetségesnél, és
   nem hagy el kötelező argumentumot;
4. minden relatív ``from ... import NÉV`` valóban létező nevet vagy testvér-
   modult hivatkozik;
5. ha a QGIS elérhető, minden hivatkozott Qt/QGIS-attribútum létezik.

A vizsgálat szándékosan konzervatív: csak azokat a neveket nézi, amelyek a
csomagban **egyértelműen egyszer** vannak definiálva, így nem ad téves riasztást
azonos nevű, de más modulból származó QGIS/Qt osztályokra.
"""

from __future__ import annotations

import ast
import os
import unittest
from typing import Dict, List, Optional, Set, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_ROOT = os.path.dirname(_HERE)
_SKIP_DIRS = {"__pycache__", ".git", "i18n"}


def _python_files() -> List[str]:
    found: List[str] = []
    for root, dirs, files in os.walk(PACKAGE_ROOT):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for name in files:
            if name.endswith(".py"):
                found.append(os.path.join(root, name))
    return sorted(found)


def _parse(path: str) -> ast.Module:
    with open(path, "r", encoding="utf-8") as handle:
        return ast.parse(handle.read(), path)


class _Signature:
    """Egy függvény vagy ``__init__`` elfogadott argumentumai."""

    def __init__(self, node: ast.AST, is_method: bool) -> None:
        args = node.args
        positional = [a.arg for a in list(args.posonlyargs) + list(args.args)]
        if is_method and positional and positional[0] in ("self", "cls"):
            positional = positional[1:]
        self.positional: List[str] = positional
        self.keyword_only: List[str] = [a.arg for a in args.kwonlyargs]
        self.accepts_var_positional = args.vararg is not None
        self.accepts_var_keyword = args.kwarg is not None
        self.default_count = len(args.defaults)
        self.kw_defaults = args.kw_defaults

    @property
    def names(self) -> Set[str]:
        return set(self.positional) | set(self.keyword_only)

    @property
    def required_count(self) -> int:
        required = len(self.positional) - self.default_count
        for default in self.kw_defaults:
            if default is None:
                required += 1
        return max(0, required)


class _DataclassSignature:
    """Egy ``@dataclass`` generált ``__init__``-jének elfogadott mezői."""

    def __init__(self, field_names: List[str], required: int) -> None:
        self.positional = list(field_names)
        self.keyword_only: List[str] = []
        self.accepts_var_positional = False
        self.accepts_var_keyword = False
        self.default_count = len(field_names) - required
        self.kw_defaults: List[Optional[ast.AST]] = []

    @property
    def names(self) -> Set[str]:
        return set(self.positional)

    @property
    def required_count(self) -> int:
        return max(0, len(self.positional) - self.default_count)


def _is_dataclass(node: ast.ClassDef) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        name = getattr(target, "attr", None) or getattr(target, "id", None)
        if name == "dataclass":
            return True
    return False


def _dataclass_signature(
    node: ast.ClassDef, classes: Dict[str, ast.ClassDef]
) -> Optional[_DataclassSignature]:
    """A generált konstruktor mezőlistája, öröklődéssel együtt.

    Ha valamelyik ősosztály nem oldható fel a csomagon belül, ``None``-t adunk
    vissza: ilyenkor inkább nem ellenőrzünk, mint hogy téves riasztást adjunk.
    """
    ordered: List[Tuple[str, bool]] = []
    for base in node.bases:
        base_name = getattr(base, "id", None) or getattr(base, "attr", None)
        base_node = classes.get(base_name) if base_name else None
        if base_node is None:
            return None
        inherited = _dataclass_signature(base_node, classes)
        if inherited is None:
            return None
        required = inherited.required_count
        for index, field_name in enumerate(inherited.positional):
            ordered.append((field_name, index < required))
    for statement in node.body:
        if not isinstance(statement, ast.AnnAssign):
            continue
        if not isinstance(statement.target, ast.Name):
            continue
        annotation = statement.annotation
        if isinstance(annotation, ast.Subscript):
            head = getattr(annotation.value, "id", "") or getattr(
                annotation.value, "attr", ""
            )
            if head == "ClassVar":
                continue
        name = statement.target.id
        ordered = [item for item in ordered if item[0] != name]
        ordered.append((name, statement.value is None))
    names = [name for name, _ in ordered]
    required_count = len([1 for _, is_required in ordered if is_required])
    return _DataclassSignature(names, required_count)


def _collect_definitions() -> Dict[str, List[Tuple[str, Optional[_Signature]]]]:
    definitions: Dict[str, List[Tuple[str, Optional[_Signature]]]] = {}
    classes: Dict[str, ast.ClassDef] = {}
    for path in _python_files():
        for node in ast.walk(_parse(path)):
            if isinstance(node, ast.ClassDef):
                classes.setdefault(node.name, node)
    for path in _python_files():
        for node in ast.walk(_parse(path)):
            if isinstance(node, ast.ClassDef):
                init = next(
                    (
                        n for n in node.body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and n.name == "__init__"
                    ),
                    None,
                )
                if init is not None:
                    signature = _Signature(init, True)
                elif _is_dataclass(node):
                    signature = _dataclass_signature(node, classes)
                else:
                    signature = None
                definitions.setdefault(node.name, []).append((path, signature))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                definitions.setdefault(node.name, []).append(
                    (path, _Signature(node, False))
                )
    return definitions


def _module_names(path: str) -> Set[str]:
    names: Set[str] = set()
    for node in _parse(path).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def _resolve_relative(current: str, level: int, module: Optional[str]) -> Optional[str]:
    parts = os.path.relpath(current, PACKAGE_ROOT).replace(os.sep, "/").split("/")[:-1]
    for _ in range(level - 1):
        if parts:
            parts.pop()
    if module:
        parts = parts + module.split(".")
    base = os.path.join(PACKAGE_ROOT, *parts) if parts else PACKAGE_ROOT
    for candidate in (base + ".py", os.path.join(base, "__init__.py")):
        if os.path.isfile(candidate):
            return candidate
    return None


class SyntaxTest(unittest.TestCase):
    def test_every_module_parses(self) -> None:
        for path in _python_files():
            with self.subTest(path=os.path.relpath(path, PACKAGE_ROOT)):
                _parse(path)


class CallSignatureTest(unittest.TestCase):
    """A csomagon belüli hívások illeszkednek a definíciókhoz."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.definitions = _collect_definitions()

    def _unique_signature(self, name: str) -> Optional[_Signature]:
        entries = self.definitions.get(name)
        if not entries or len(entries) != 1:
            return None
        return entries[0][1]

    def test_keyword_arguments_are_accepted(self) -> None:
        for path in _python_files():
            relative = os.path.relpath(path, PACKAGE_ROOT)
            for node in ast.walk(_parse(path)):
                if not isinstance(node, ast.Call):
                    continue
                keywords = [k.arg for k in node.keywords if k.arg]
                if not keywords:
                    continue
                if isinstance(node.func, ast.Name):
                    name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    name = node.func.attr
                else:
                    continue
                signature = self._unique_signature(name)
                if signature is None or signature.accepts_var_keyword:
                    continue
                unknown = [k for k in keywords if k not in signature.names]
                self.assertEqual(
                    unknown, [],
                    "{0}:{1} – a(z) {2}(...) hívás ismeretlen kulcsszót ad át: "
                    "{3}".format(relative, node.lineno, name, unknown),
                )

    def test_positional_arguments_fit(self) -> None:
        for path in _python_files():
            relative = os.path.relpath(path, PACKAGE_ROOT)
            for node in ast.walk(_parse(path)):
                if not isinstance(node, ast.Call):
                    continue
                if any(isinstance(a, ast.Starred) for a in node.args):
                    continue
                if any(k.arg is None for k in node.keywords):
                    continue
                if not isinstance(node.func, ast.Name):
                    continue
                signature = self._unique_signature(node.func.id)
                if signature is None:
                    continue
                if not signature.accepts_var_positional:
                    self.assertLessEqual(
                        len(node.args), len(signature.positional),
                        "{0}:{1} – a(z) {2}(...) hívás túl sok pozicionális "
                        "argumentumot ad át.".format(
                            relative, node.lineno, node.func.id
                        ),
                    )
                supplied = len(node.args) + len([k for k in node.keywords if k.arg])
                self.assertGreaterEqual(
                    supplied, signature.required_count,
                    "{0}:{1} – a(z) {2}(...) hívásból kötelező argumentum "
                    "hiányzik.".format(relative, node.lineno, node.func.id),
                )


class QtEnumTest(unittest.TestCase):
    """Minden Qt/QGIS-attribútum létezik a futtató verzióban.

    A PyQt6 csak a hatókörös enumokat ismeri (``Qt.TextFormat.RichText``); a
    régi, hatókör nélküli forma ``AttributeError``-t ad, de csak futásidőben.
    """

    def test_qt_attributes_exist(self) -> None:
        try:
            import qgis.core
            import qgis.gui
            from qgis.PyQt import QtCore, QtGui, QtPrintSupport, QtWidgets
        except ImportError:
            self.skipTest("QGIS nem érhető el.")
        names = {"QtCore": QtCore, "QtGui": QtGui, "QtWidgets": QtWidgets}
        for module in (qgis.core, qgis.gui, QtCore, QtGui, QtWidgets, QtPrintSupport):
            for name in dir(module):
                if isinstance(getattr(module, name), type):
                    names.setdefault(name, getattr(module, name))
        missing: List[str] = []
        for path in _python_files():
            relative = os.path.relpath(path, PACKAGE_ROOT)
            for node in ast.walk(_parse(path)):
                chain: List[str] = []
                target: ast.AST = node
                while isinstance(target, ast.Attribute):
                    chain.insert(0, target.attr)
                    target = target.value
                if not chain or not isinstance(target, ast.Name):
                    continue
                owner = names.get(target.id)
                for attribute in chain if owner is not None else ():
                    if not hasattr(owner, attribute):
                        missing.append("{0}:{1} – {2}.{3}".format(
                            relative, node.lineno, target.id, ".".join(chain)
                        ))
                        break
                    owner = getattr(owner, attribute)
                    if not isinstance(owner, (type, type(QtCore))):
                        break
        self.assertEqual(missing, [])


class RelativeImportTest(unittest.TestCase):
    @staticmethod
    def _optional_imports(tree: ast.Module) -> Set[int]:
        """A ``try: … except: …`` blokkban álló importok szándékosan opcionálisak."""
        optional: Set[int] = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Try) or not node.handlers:
                continue
            for statement in node.body:
                for inner in ast.walk(statement):
                    if isinstance(inner, (ast.Import, ast.ImportFrom)):
                        optional.add(id(inner))
        return optional

    def test_relative_imports_resolve(self) -> None:
        for path in _python_files():
            relative = os.path.relpath(path, PACKAGE_ROOT)
            tree = _parse(path)
            optional = self._optional_imports(tree)
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom) or not node.level:
                    continue
                if id(node) in optional:
                    continue
                target = _resolve_relative(path, node.level, node.module)
                self.assertIsNotNone(
                    target,
                    "{0}:{1} – a relatív import célmodulja nem található: "
                    "{2}".format(relative, node.lineno, node.module),
                )
                available = _module_names(target)
                package_dir = os.path.dirname(target)
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    if alias.name in available:
                        continue
                    # testvérmodul importja: ``from . import charts``
                    sibling = os.path.join(package_dir, alias.name + ".py")
                    sibling_pkg = os.path.join(package_dir, alias.name, "__init__.py")
                    self.assertTrue(
                        os.path.isfile(sibling) or os.path.isfile(sibling_pkg),
                        "{0}:{1} – a(z) {2} név nem található a(z) {3} "
                        "modulban.".format(
                            relative, node.lineno, alias.name,
                            os.path.relpath(target, PACKAGE_ROOT),
                        ),
                    )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
