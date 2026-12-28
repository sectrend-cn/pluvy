"""Go field consumption retains negative evidence beside actual serialization."""

from typing import Literal

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.engine import registry
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ExternalProfile,
    ExternalSemanticsOptions,
    FieldConsumer,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.project import ProjectUsage
from pluvy.source import Language, Source


def _unused_with_session(
    policy: Policy, *files: tuple[str, str]
) -> tuple[set[str], frozenset[DeclarationKey]]:
    sources = tuple(Source(path, code.encode(), Language.GO) for path, code in files)
    session = AnalysisSession(policy)
    findings = registry().analyze_sources(sources, policy, session=session)
    return (
        {
            "Unused field '" + finding.message.split("'")[1] + "'"
            for finding in findings
            if finding.rule == "unused.field"
        },
        session.external_semantic_usage.matched(),
    )


def _unused(*files: tuple[str, str], policy: Policy | None = None) -> set[str]:
    return _unused_with_session(policy if policy is not None else Policy(), *files)[0]


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize(
    "operation", ["Marshal(v)", 'MarshalIndent(v, "", "  ")', "NewEncoder(os.Stdout).Encode(v)"]
)
def test_only_serialized_visible_fields_are_consumed(encoding: str, operation: str) -> None:
    code = f"""package main
import ("encoding/{encoding}"; "os")
type Leaf struct {{ Nested string }}
type Value struct {{
 Visible string; Child map[string][]*Leaf
 Hidden string `{encoding}:"-"`; private string
}}
type Untouched struct {{ Unused string }}
func main() {{ v := Value{{}}; {encoding}.{operation} }}
"""
    assert _unused(("main.go", code)) == {
        "Unused field 'Hidden'",
        "Unused field 'private'",
        "Unused field 'Unused'",
    }


@pytest.mark.parametrize(
    "encoding,method",
    [
        ("json", "MarshalJSON() ([]byte, error) { return nil, nil }"),
        ("xml", "MarshalXML(e *xml.Encoder, start xml.StartElement) error { return nil }"),
    ],
)
def test_custom_marshaler_does_not_consume_its_storage(encoding: str, method: str) -> None:
    code = f"""package main
import "encoding/{encoding}"
type Value struct {{ Hidden string }}
func (v Value) {method}
func main() {{ {encoding}.Marshal(Value{{}}) }}
"""
    assert _unused(("main.go", code)) == {"Unused field 'Hidden'"}


def test_generic_forwarding_uses_actual_call_bindings_across_files() -> None:
    files = (
        (
            "types.go",
            "package main\ntype Used struct { Read string }; type Other struct { Unread string }",
        ),
        (
            "encode.go",
            """package main
import "encoding/json"
func encode[T Used | Other](v T) { json.Marshal(v) }
""",
        ),
        ("main.go", "package main\nfunc main() { encode(Used{}) }"),
    )
    assert _unused(*files) == {"Unused field 'Unread'"}


@pytest.mark.parametrize("operator", ["==", "!="])
def test_equality_reads_values_but_not_pointer_targets(operator: str) -> None:
    code = f"""package main
type Value struct {{ Read string }}
type Pointer struct {{ Unread string }}
func main() {{ a := Value{{}}; b := Pointer{{}}; _ = a {operator} Value{{}}; _ = &b {operator} &b }}
"""
    assert _unused(("main.go", code)) == {"Unused field 'Unread'"}


def test_deep_equal_reads_private_nested_fields() -> None:
    code = """package main
import "reflect"
type Child struct { private string }
type Value struct { Child *Child `json:"-"` }
func main() { reflect.DeepEqual(&Value{}, &Value{}) }
"""
    assert _unused(("main.go", code)) == set()


def test_cross_package_generic_call() -> None:
    files = (
        (
            "helper/encode.go",
            """package helper
import "encoding/json"
func Encode[T any](v T) { json.Marshal(v) }
""",
        ),
        (
            "main.go",
            """package main
import "example/helper"
type Value struct { Read string }; type Other struct { Unread string }
func main() { helper.Encode[Value](Value{}) }
""",
        ),
    )
    assert _unused(*files) == {"Unused field 'Unread'"}


@pytest.mark.parametrize("encoding", ["json", "xml"])
def test_embedded_structs(encoding: str) -> None:
    code = f"""package main
import "encoding/{encoding}"
type embedded struct {{ Read string }}
type Ignored struct {{ Unread string }}
type Value struct {{ *embedded; Ignored `{encoding}:"-"` }}
func main() {{ {encoding}.Marshal(Value{{}}) }}
"""
    assert _unused(("main.go", code)) == {"Unused field 'Unread'"}


def test_unstructured_converter_and_shadowed_serializer() -> None:
    code = """package main
import "k8s.io/apimachinery/pkg/runtime"
type Value struct { Read string; Hidden string `json:"-"` }
func main() { runtime.DefaultUnstructuredConverter.ToUnstructured(&Value{}) }
"""
    assert _unused(("main.go", code)) == {"Unused field 'Hidden'"}


def test_pointer_variables_and_nested_pointer_fields_do_not_read_targets() -> None:
    code = """package main
type Leaf struct { Unread string }
type Value struct { Read *Leaf }
func main() { p := &Leaf{}; _ = p == nil; _ = Value{} == Value{} }
"""
    assert _unused(("main.go", code)) == {"Unused field 'Unread'"}


def test_encoder_alias_and_type_alias() -> None:
    code = """package main
import (wire "encoding/json"; "os")
type Value struct { Read string; Hidden string `json:"-"` }
type Alias = Value
func main() { encoder := wire.NewEncoder(os.Stdout); encoder.Encode(Alias{}) }
"""
    assert _unused(("main.go", code)) == {"Unused field 'Hidden'"}


def test_uncalled_generic_does_not_consume_constraint_fields() -> None:
    code = """package main
import "encoding/json"
type Value struct { Unread string }
func encode[T Value](v T) { json.Marshal(v) }
func main() {}
"""
    assert _unused(("main.go", code)) == {"Unused field 'Unread'"}


def test_type_name_is_not_shadowed_by_receiver_method() -> None:
    code = """package main
import "encoding/xml"
type settings struct { Read string }
type Runner struct {}
func (r Runner) settings() { value := settings{}; xml.Marshal(value) }
func main() { Runner{}.settings() }
"""
    assert _unused(("main.go", code)) == set()


def test_unrelated_marshal_method_is_not_a_consumer() -> None:
    code = """package main
type Value struct { Unread string }
type Encoder struct {}
func (e Encoder) Marshal(v Value) {}
func main() { json := Encoder{}; json.Marshal(Value{}) }
"""
    assert _unused(("main.go", code)) == {"Unused field 'Unread'"}


_K8S_CONVERTER_SOURCE = """package main
import "k8s.io/apimachinery/pkg/runtime"
type Value struct { Read string; Hidden string `json:"-"` }
func main() { runtime.DefaultUnstructuredConverter.ToUnstructured(&Value{}) }
"""


def test_default_k8s_profile_consumes_fields_without_liveness_match() -> None:
    unused, matched = _unused_with_session(Policy(), ("main.go", _K8S_CONVERTER_SOURCE))
    assert unused == {"Unused field 'Hidden'"}
    assert matched == frozenset()


def test_disabled_k8s_profile_stops_field_consumption() -> None:
    policy = Policy(
        external_semantics=ExternalSemanticsOptions(disable_builtin_profiles=("k8s-apimachinery",))
    )
    assert _unused(("main.go", _K8S_CONVERTER_SOURCE), policy=policy) == {
        "Unused field 'Read'",
        "Unused field 'Hidden'",
    }


@pytest.mark.parametrize(
    "call",
    [
        pytest.param("codec.ToFields(&Value{})", id="plain"),
        pytest.param("codec.ToFields(/* value */ &Value{})", id="commented"),
    ],
)
def test_custom_field_consumer_consumes_fields_and_records_liveness(call: str) -> None:
    origin = "external_semantics/custom.json"
    policy = Policy(
        external_semantics=ExternalSemanticsOptions(
            profiles=(
                ConfiguredExternalProfile(
                    profile=ExternalProfile(
                        schema_version=1,
                        id="custom-go",
                        languages=("go",),
                        declarations=(FieldConsumer(call="example/codec.ToFields"),),
                    ),
                    origin=origin,
                ),
            )
        )
    )
    code = f"""package main
import "example/codec"
type Value struct {{ Read string; Hidden string `json:"-"` }}
func main() {{ {call} }}
"""
    unused, matched = _unused_with_session(policy, ("main.go", code))
    assert unused == {"Unused field 'Hidden'"}
    assert matched == frozenset({(origin, "custom-go", 0)})


def test_unwired_context_uses_empty_external_semantics_without_consuming() -> None:
    parser = tree_parser(Language.GO)
    source = Source("main.go", _K8S_CONVERTER_SOURCE.encode(), Language.GO)
    context = parser.parse(source, Policy())
    index = SemanticIndex(context, GoSemanticSyntax().for_session())
    context.semantic_index = index
    project = ProjectUsage((index,))
    project.prepare()
    assert project.evidence().contract_reads == frozenset()


@pytest.mark.parametrize(
    "declared_call,consumption,go_call,type_body,unused",
    [
        pytest.param(
            "encoding/json.Marshal",
            "json",
            "json.Marshal(&Value{})",
            """type Value struct { Read string; Hidden string `json:"-"` }""",
            {"Unused field 'Hidden'"},
            id="json",
        ),
        pytest.param(
            "reflect.DeepEqual",
            "json",
            "reflect.DeepEqual(&Value{}, &Value{})",
            """type Child struct { private string }
type Value struct { Child *Child `json:"-"` }""",
            set(),
            id="deep-equal",
        ),
        pytest.param(
            "encoding/xml.Marshal",
            "json",
            "xml.Marshal(Value{})",
            """type Value struct { Read string; Hidden string `xml:"-"` }""",
            {"Unused field 'Hidden'"},
            id="xml",
        ),
    ],
)
def test_standard_library_consumer_shadowing_custom_declaration_records_liveness(
    declared_call: str,
    consumption: Literal["json"],
    go_call: str,
    type_body: str,
    unused: set[str],
) -> None:
    origin = "external_semantics/custom.json"
    policy = Policy(
        external_semantics=ExternalSemanticsOptions(
            profiles=(
                ConfiguredExternalProfile(
                    profile=ExternalProfile(
                        schema_version=1,
                        id="custom-go",
                        languages=("go",),
                        declarations=(FieldConsumer(call=declared_call, consumption=consumption),),
                    ),
                    origin=origin,
                ),
            )
        )
    )
    code = f"""package main
import (
    "encoding/json"
    "encoding/xml"
    "reflect"
)
{type_body}
func main() {{ {go_call} }}
"""
    actual_unused, matched = _unused_with_session(policy, ("main.go", code))
    assert actual_unused == unused
    assert matched == frozenset({(origin, "custom-go", 0)})
