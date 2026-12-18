"""Tool protocol, registry, and stdlib-only @tool decorator with duck-typed Pydantic support."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, get_type_hints, overload

from nanotask.core.cancellation import CancellationToken
from nanotask.core.types import Artifact, RunState, ToolResult, ToolSpec


@dataclass(slots=True)
class ToolContext:
    run_id: str
    turn: int
    call_id: str
    cancel: CancellationToken
    state: RunState
    deps: dict[str, Any] = field(default_factory=dict)
    _artifacts: list[Artifact] = field(default_factory=list)

    def emit_artifact(self, artifact: Artifact) -> None:
        self._artifacts.append(artifact)

    def collected_artifacts(self) -> tuple[Artifact, ...]:
        return tuple(self._artifacts)


class Tool(Protocol):
    @property
    def spec(self) -> ToolSpec: ...

    async def execute(self, arguments: Mapping[str, Any], ctx: ToolContext) -> ToolResult: ...


def _is_pydantic_model_type(annotation: Any) -> bool:
    return (
        isinstance(annotation, type)
        and callable(getattr(annotation, "model_json_schema", None))
        and callable(getattr(annotation, "model_validate", None))
    )


def _json_type_for(annotation: Any) -> str:
    if annotation is bool:
        return "boolean"
    if annotation is int:
        return "integer"
    if annotation is float:
        return "number"
    if annotation in {list, tuple}:
        return "array"
    if annotation is dict:
        return "object"
    return "string"


def _schema_from_signature(fn: Callable[..., Any]) -> tuple[dict[str, Any], type[Any] | None, bool]:
    sig = inspect.signature(fn)
    try:
        hints = get_type_hints(fn)
    except Exception:
        hints = {}
    params = list(sig.parameters.values())
    has_ctx = bool(params and params[-1].name in {"ctx", "context"})
    arg_params = params[:-1] if has_ctx else params

    if len(arg_params) == 1:
        ann = hints.get(arg_params[0].name, arg_params[0].annotation)
        if _is_pydantic_model_type(ann):
            schema: dict[str, Any] = ann.model_json_schema()
            return schema, ann, has_ctx

    properties: dict[str, Any] = {}
    required: list[str] = []
    for p in arg_params:
        ann = hints.get(p.name, p.annotation)
        properties[p.name] = {"type": _json_type_for(ann)}
        if p.default is inspect.Parameter.empty:
            required.append(p.name)
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    return schema, None, has_ctx


class FunctionTool:
    """Adapts an async or sync Python callable into the Tool protocol."""

    def __init__(
        self,
        fn: Callable[..., Any],
        *,
        name: str | None = None,
        description: str = "",
        read_only: bool = False,
        idempotent: bool = False,
        tags: Iterable[str] = (),
        parameters: dict[str, Any] | None = None,
    ) -> None:
        inferred_schema, model_cls, has_ctx = _schema_from_signature(fn)
        self._fn = fn
        self._model_cls = model_cls
        self._has_ctx = has_ctx
        self._spec = ToolSpec(
            name=name or fn.__name__,
            description=description or (inspect.getdoc(fn) or "").strip(),
            parameters=parameters if parameters is not None else inferred_schema,
            read_only=read_only,
            idempotent=idempotent,
            tags=frozenset(tags),
        )

    @property
    def spec(self) -> ToolSpec:
        return self._spec

    async def execute(self, arguments: Mapping[str, Any], ctx: ToolContext) -> ToolResult:
        raw_args = dict(arguments)
        if self._model_cls is not None:
            parsed = self._model_cls.model_validate(raw_args)
            call_outcome = self._fn(parsed, ctx) if self._has_ctx else self._fn(parsed)
        else:
            call_outcome = self._fn(**raw_args, ctx=ctx) if self._has_ctx else self._fn(**raw_args)

        if inspect.isawaitable(call_outcome):
            value = await call_outcome
        else:
            value = call_outcome

        if isinstance(value, ToolResult):
            extra = ctx.collected_artifacts()
            merged_artifacts = (*value.artifacts, *extra) if extra else value.artifacts
            return ToolResult(
                call_id=value.call_id or ctx.call_id,
                name=value.name or self._spec.name,
                parts=value.parts,
                artifacts=merged_artifacts,
                is_error=value.is_error,
                metadata=value.metadata,
            )
        return ToolResult.ok(
            str(value),
            call_id=ctx.call_id,
            name=self._spec.name,
            artifacts=ctx.collected_artifacts(),
        )


@overload
def tool(
    fn: Callable[..., Any],
    *,
    name: str | None = None,
    description: str = "",
    read_only: bool = False,
    idempotent: bool = False,
    tags: Iterable[str] = (),
    parameters: dict[str, Any] | None = None,
) -> FunctionTool: ...


@overload
def tool(
    fn: None = None,
    *,
    name: str | None = None,
    description: str = "",
    read_only: bool = False,
    idempotent: bool = False,
    tags: Iterable[str] = (),
    parameters: dict[str, Any] | None = None,
) -> Callable[[Callable[..., Any]], FunctionTool]: ...


def tool(
    fn: Callable[..., Awaitable[Any] | Any] | None = None,
    *,
    name: str | None = None,
    description: str = "",
    read_only: bool = False,
    idempotent: bool = False,
    tags: Iterable[str] = (),
    parameters: dict[str, Any] | None = None,
) -> FunctionTool | Callable[[Callable[..., Any]], FunctionTool]:
    """Decorator turning a typed Python function into a Tool instance."""

    def decorator(func: Callable[..., Any]) -> FunctionTool:
        return FunctionTool(
            func,
            name=name,
            description=description,
            read_only=read_only,
            idempotent=idempotent,
            tags=tags,
            parameters=parameters,
        )

    if fn is not None:
        return decorator(fn)
    return decorator


class ToolRegistry:
    """Explicit map from tool name to Tool implementation; rejects duplicates fail-closed."""

    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        for item in tools:
            self.register(item)

    def register(self, item: Tool, *, replace: bool = False) -> None:
        name = item.spec.name
        if not name:
            raise ValueError("tool name cannot be empty")
        if name in self._tools and not replace:
            raise ValueError(f"duplicate tool registration: {name}")
        self._tools[name] = item

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(self._tools.keys())

    def specs(self) -> list[ToolSpec]:
        return [item.spec for item in self._tools.values()]

    def subset(self, allowed_names: Iterable[str]) -> ToolRegistry:
        allowed = set(allowed_names)
        return ToolRegistry(t for n, t in self._tools.items() if n in allowed)
