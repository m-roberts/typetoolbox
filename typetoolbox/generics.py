import types
import typing
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from functools import reduce
from operator import or_
from typing import Any, ClassVar, Generic, Protocol, TypeVar, Union, cast

from .utils import get_subclasses

_GENERIC_ALIAS_TYPE = getattr(typing, "_GenericAlias", None)
_SPECIAL_GENERIC_ALIAS_TYPE = getattr(typing, "_SpecialGenericAlias", None)
TypingGenericAlias: tuple[type, ...] = tuple(
    alias_type
    for alias_type in (_GENERIC_ALIAS_TYPE, _SPECIAL_GENERIC_ALIAS_TYPE, types.GenericAlias)
    if isinstance(alias_type, type)
)
GenericDefinitionClasses = (Generic, Protocol)
_NON_GENERIC_ORIGINS = {Union, tuple, Callable, ClassVar, types.UnionType}


@dataclass(frozen=True)
class SpecializationInfo:
    implementation: type
    resolved_alias: object
    resolved_args: tuple[object, ...]
    mapping: dict[str, object]
    is_generic: bool


def _apply_type_args(tp: object, args: tuple[object, ...]) -> object:
    if not args:
        return tp

    if isinstance(tp, types.UnionType):
        return reduce(or_, args)

    copy_with = getattr(tp, "copy_with", None)
    if callable(copy_with):
        return copy_with(args)

    target = getattr(tp, "__origin__", None) or tp
    tp_any = cast(Any, target)
    if len(args) == 1:
        try:
            return tp_any[args[0]]
        except TypeError:
            pass

    try:
        return tp_any[args]
    except TypeError:
        return tp


class _GenericTypeMapMeta(type):
    """
    Metaclass for GenericTypeMap that implements caching of instances.
    """

    _cache: dict[object, "GenericTypeMap"] = {}

    def __call__(cls, mapped_type: object):
        if mapped_type in cls._cache:
            return cls._cache[mapped_type]
        instance = super().__call__(mapped_type)
        cls._cache[mapped_type] = instance
        return instance


class GenericTypeMap(metaclass=_GenericTypeMapMeta):
    """
    A class that represents a mapping between generic types and their implementations.

    This class allows you to define a mapping between generic types and their corresponding
    implementations. It provides methods to access and modify the mapping.

    Example:
        ```python
        class Node(Generic[T]):
            pass

        class IntNode(Node[int]):
            pass

        mapping = GenericTypeMap(Node)

        mapping["T"] # Returns int
        mapping[T] # Returns int
        ```
    """

    def __init__(self, cls: object):
        self._inner_map: dict[str, object] = {}

        mapping = self._build_map(cls)

        for k, v in mapping.items():
            lookup = self._lookup_key(k)
            if isinstance(lookup, str):
                self._inner_map[lookup] = v

    @classmethod
    def _get_generic_definitions(cls, type_cls: object):
        queue = deque()
        queue.append(type_cls)
        aliases = []

        if root_origin := (getattr(type_cls, "__origin__", None)):
            queue.append(root_origin)

        while queue:
            type_check = queue.popleft()
            if getattr(type_check, "__origin__", None) in GenericDefinitionClasses:
                aliases.append(type_check)

            for base in getattr(type_check, "__orig_bases__", ()):  # pragma: no branch
                queue.append(base)
                if orig := getattr(base, "__origin__", None):
                    queue.append(orig)

        return aliases

    @classmethod
    def _get_generic_implementations(cls, type_cls: object):
        queue = deque()
        queue.append(type_cls)
        if orig := getattr(type_cls, "__origin__", None):
            queue.append(orig)

        aliases = []
        while queue:
            type_check = queue.popleft()
            if (
                _GENERIC_ALIAS_TYPE is not None
                and type(type_check) is _GENERIC_ALIAS_TYPE
                and getattr(type_check, "__origin__", None) not in GenericDefinitionClasses
            ):
                aliases.append(type_check)

            for base in getattr(type_check, "__orig_bases__", ()):  # pragma: no branch
                queue.append(base)
                if base_orig := getattr(base, "__origin__", None):
                    queue.append(base_orig)

        return aliases

    @classmethod
    def _close_off_possible_type_aliases(
        cls,
        mapping: dict[TypeVar | str, object],
    ) -> None:
        found_link = False

        for k, v in list(mapping.items()):
            if isinstance(v, TypeVar) and v != k:
                linked = mapping.get(v)
                if linked is not None and linked != v:
                    mapping[k] = linked
                    found_link = True

        if found_link:
            cls._close_off_possible_type_aliases(mapping)

    @classmethod
    def _build_map(cls, type_cls: object) -> dict[TypeVar | str, object]:
        generic_definitions = cls._get_generic_definitions(type_cls)

        generic_implementations = cls._get_generic_implementations(type_cls)

        generic_definitions.reverse()
        generic_implementations.reverse()

        mapping: dict[TypeVar | str, object] = {}

        for definition in generic_definitions:
            additions = dict(zip(definition.__args__, definition.__args__, strict=False))
            mapping = {**mapping, **additions}

        reduced_generic_definitions = generic_definitions[: len(generic_implementations)]

        for definition, implementation in zip(
            reduced_generic_definitions,
            generic_implementations,
            strict=False,
        ):
            additions = dict(zip(definition.__args__, implementation.__args__, strict=False))
            mapping = {**mapping, **additions}

        cls._close_off_possible_type_aliases(mapping)

        return mapping

    @classmethod
    def _lookup_key(cls, key: object) -> object:
        if isinstance(key, TypeVar):
            return key.__name__
        return key

    def is_mapping_generic(self) -> bool:
        for value in self._inner_map.values():
            if isinstance(value, TypeVar):
                return True
        return False

    def is_mapping_specialized(self) -> bool:
        return not self.is_mapping_generic()

    def __getitem__(self, key: TypeVar | str):
        lookup = self._lookup_key(key)
        if not isinstance(lookup, str):
            raise KeyError(key)
        return self._inner_map[lookup]

    def __setitem__(self, key: TypeVar | str, value: object):
        raise ValueError("Cannot set items in a GenericTypeMap")

    def values(self):
        return self._inner_map.values()

    def get(self, key: object, default=None):
        lookup = self._lookup_key(key)
        if not isinstance(lookup, str):
            return default
        return self._inner_map.get(lookup, default)

    def items(self):
        return self._inner_map.items()

    def __eq__(self, value: object) -> bool:
        if not isinstance(value, GenericTypeMap):
            return False
        return self._inner_map == value._inner_map

    def __repr__(self) -> str:
        return f"GenericTypeMap({self._inner_map})"


def get_generic_bases(cls: type, filter: Callable[[object], bool] = lambda _t: True):
    queue = deque()
    queue.append(cls)
    items = []
    while queue:
        t = queue.popleft()

        for sub in getattr(t, "__orig_bases__", ()):  # pragma: no branch
            queue.append(sub)
            if orig := getattr(sub, "__origin__", None):
                queue.append(orig)

            if filter(sub):
                items.append(sub)

    return items


def is_generic_type(tp: object):
    """Test if the given type is a generic type. This includes Generic itself, but
    excludes special typing constructs such as Union, Tuple, Callable, ClassVar.
    Example:

        is_generic_type(int) == False
        is_generic_type(Union[int, str]) == False
        is_generic_type(Union[int, T]) == False
        is_generic_type(ClassVar[List[int]]) == False
        is_generic_type(Callable[..., T]) == False

        is_generic_type(Generic) == True
        is_generic_type(Generic[T]) == True
        is_generic_type(Iterable[int]) == True
        is_generic_type(Mapping) == True
        is_generic_type(MutableMapping[T, List[int]]) == True
        is_generic_type(Sequence[Union[str, bytes]]) == True
    """

    if isinstance(tp, type):
        return issubclass(tp, Generic)

    if not isinstance(tp, TypingGenericAlias):
        return False

    origin = getattr(tp, "__origin__", None)
    return origin not in _NON_GENERIC_ORIGINS


def get_generic_type_args(tp: object):
    queue = deque()
    queue.append(tp)

    while queue:
        type_check = queue.popleft()
        if origin_type := getattr(type_check, "__origin__", None):
            queue.append(origin_type)
            if origin_type in GenericDefinitionClasses:
                return type_check.__args__

        for base in getattr(type_check, "__orig_bases__", ()):  # pragma: no branch
            queue.append(base)
            if base_origin := getattr(base, "__origin__", None):
                queue.append(base_origin)
    return ()


def try_to_map_generic_args_to_specialization(
    generic_type: object,
    specialization_type: object,
) -> object:
    generic_mapping = GenericTypeMap(generic_type)
    specialization_mapping = GenericTypeMap(specialization_type)

    if generic_mapping.is_mapping_specialized():
        return generic_type

    output_args = []

    generic_args = get_generic_type_args(generic_type)

    for arg in generic_args:
        if from_specialization := specialization_mapping.get(arg):
            output_args.append(from_specialization)
            continue

        if from_generic := generic_mapping.get(arg):
            if linked_to_generic := specialization_mapping.get(from_generic):
                output_args.append(linked_to_generic)
                continue

        output_args.append(arg)

    return _apply_type_args(generic_type, tuple(output_args))


def get_generic_type(obj: object):
    """Get the generic type of an object if possible, or runtime class otherwise.
    Examples::
        class Node(Generic[T]):
            ...
        type(Node[int]()) == Node
        get_generic_type(Node[int]()) == Node[int]
        get_generic_type(Node[T]()) == Node[T]
        get_generic_type(1) == int
    """

    gen_type = getattr(obj, "__orig_class__", None)
    return gen_type if gen_type is not None else type(obj)


def get_generic_mapping(obj_or_type: object) -> GenericTypeMap:
    """Build a GenericTypeMap from either a type alias, class, or object instance."""

    if isinstance(obj_or_type, GenericTypeMap):
        return obj_or_type

    if isinstance(obj_or_type, type) or isinstance(obj_or_type, TypingGenericAlias):
        return GenericTypeMap(obj_or_type)

    return GenericTypeMap(get_generic_type(obj_or_type))


def _resolve_typevars_inner(tp: object, mapping: GenericTypeMap, *, strict: bool) -> object:
    if isinstance(tp, TypeVar):
        resolved = mapping.get(tp)
        if resolved is None or resolved is tp:
            if strict:
                raise ValueError(f"Unable to resolve TypeVar '{tp.__name__}'")
            return tp
        return _resolve_typevars_inner(resolved, mapping, strict=strict)

    if isinstance(tp, list):
        return [_resolve_typevars_inner(item, mapping, strict=strict) for item in tp]

    if isinstance(tp, tuple):
        return tuple(_resolve_typevars_inner(item, mapping, strict=strict) for item in tp)

    args = getattr(tp, "__args__", None)
    if not args:
        return tp

    resolved_args = tuple(_resolve_typevars_inner(arg, mapping, strict=strict) for arg in args)
    return _apply_type_args(tp, resolved_args)


def resolve_typevars(
    tp: object, mapping_source: GenericTypeMap | object, *, strict: bool = False
) -> object:
    """Resolve TypeVars in a nested type expression using GenericTypeMap values."""

    mapping = get_generic_mapping(mapping_source)
    return _resolve_typevars_inner(tp, mapping, strict=strict)


def find_specializations(
    base_generic: object,
    *,
    where: Callable[[tuple[object, ...]], bool] | None = None,
) -> list[type]:
    """Find subclasses that fully close the generic args for the provided base."""

    infos = inspect_specializations(base_generic, include_generic=False)

    predicate = where if where is not None else lambda _args: True
    return [
        info.implementation
        for info in infos
        if info.resolved_args and predicate(info.resolved_args)
    ]


def inspect_specializations(
    base_generic: object,
    *,
    include_generic: bool = False,
    where: Callable[[SpecializationInfo], bool] | None = None,
) -> list[SpecializationInfo]:
    """Inspect generic specializations and return rich discovery information."""

    root = getattr(base_generic, "__origin__", None) or base_generic
    if not isinstance(root, type):
        return []

    predicate = where if where is not None else lambda _info: True
    base_args = get_generic_type_args(base_generic)

    specializations: list[SpecializationInfo] = []
    seen: set[type] = set()

    for sub in get_subclasses(root):
        if sub in seen:
            continue
        seen.add(sub)

        resolved_alias = try_to_map_generic_args_to_specialization(base_generic, sub)
        specialization_map = GenericTypeMap(resolved_alias)

        resolved_args = tuple(specialization_map.get(arg, arg) for arg in base_args)
        is_concrete_specialization = bool(resolved_args) and not any(
            isinstance(arg, TypeVar) for arg in resolved_args
        )
        if not include_generic and not is_concrete_specialization:
            continue

        info = SpecializationInfo(
            implementation=sub,
            resolved_alias=resolved_alias,
            resolved_args=resolved_args,
            mapping=dict(specialization_map.items()),
            is_generic=not is_concrete_specialization,
        )
        if predicate(info):
            specializations.append(info)

    return specializations


def find_specializations_by_args(base_generic: object, args: tuple[object, ...]) -> list[type]:
    """Find all concrete specializations for a base generic with exact resolved args."""

    return [
        info.implementation
        for info in inspect_specializations(base_generic, include_generic=False)
        if info.resolved_args == args
    ]


def build_specialization_index(base_generic: object) -> dict[tuple[object, ...], list[type]]:
    """Build an index from resolved args to matching implementations."""

    index: dict[tuple[object, ...], list[type]] = {}
    for info in inspect_specializations(base_generic, include_generic=False):
        bucket = index.setdefault(info.resolved_args, [])
        bucket.append(info.implementation)

    return index
