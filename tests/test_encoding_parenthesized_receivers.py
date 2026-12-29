"""Parenthesized callees and receivers retain serialization and field-consumption evidence."""

import pytest
import tree_sitter_go
from tree_sitter import Language as Grammar
from tree_sitter import Parser

from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import Finding
from pluvy.engine import check, registry
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ExternalProfile,
    ExternalSemanticsOptions,
    FieldConsumer,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.languages.alias_syntax import GrammarNames
from pluvy.parsing.treesitter import walk
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_K8S_CALL = "k8s.io/apimachinery/pkg/runtime.DefaultUnstructuredConverter.ToUnstructured"
_CUSTOM_ORIGIN = "external_semantics/custom.json"
_JSON_STRINGIFY = "export const data = (/* serialize */ JSON.stringify)({a:1});"


def _broad(code: str, language: Language, path: str) -> tuple[Finding, ...]:
    findings = check(Source(path, code.encode(), language), Policy())
    return tuple(finding for finding in findings if finding.rule == "type.broad")


def _go_unused(policy: Policy, code: str) -> tuple[set[str], frozenset[DeclarationKey]]:
    session = AnalysisSession(policy)
    findings = registry().analyze_sources(
        (Source("main.go", code.encode(), Language.GO),), policy, session=session
    )
    unused = {finding.message for finding in findings if finding.rule == "unused.field"}
    return unused, session.external_semantic_usage.matched()


def _k8s_code(call: str) -> str:
    return f"""package main
import run "k8s.io/apimachinery/pkg/runtime"
type Value struct {{ Read string }}
func send(e Value) {{ _, _ = ({call})(&e) }}
"""


def _json_code(call: str) -> str:
    return f"""package main
import "encoding/json"
type Value struct {{ Read string }}
func send(e Value) {{ _, _ = ({call})(&e) }}
"""


def _custom_field_consumer_policy() -> Policy:
    return Policy(
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=("k8s-apimachinery",),
            profiles=(
                ConfiguredExternalProfile(
                    profile=ExternalProfile(
                        schema_version=1,
                        id="custom-go",
                        languages=("go",),
                        declarations=(FieldConsumer(call=_K8S_CALL),),
                    ),
                    origin=_CUSTOM_ORIGIN,
                ),
            ),
        )
    )


@pytest.mark.parametrize(
    "call",
    [
        "run.DefaultUnstructuredConverter.ToUnstructured",
        " /* call */ run.DefaultUnstructuredConverter.ToUnstructured ",
    ],
)
def test_go_parenthesized_k8s_consumer_uses_builtin_profile(call: str) -> None:
    unused, matched = _go_unused(Policy(), _k8s_code(call))
    assert unused == set()
    assert matched == frozenset()


@pytest.mark.parametrize(
    "call",
    [
        "run.DefaultUnstructuredConverter.ToUnstructured",
        " /* call */ run.DefaultUnstructuredConverter.ToUnstructured ",
    ],
)
def test_go_parenthesized_k8s_consumer_records_custom_profile_liveness(call: str) -> None:
    unused, matched = _go_unused(_custom_field_consumer_policy(), _k8s_code(call))
    assert unused == set()
    assert matched == frozenset({(_CUSTOM_ORIGIN, "custom-go", 0)})


@pytest.mark.parametrize("call", ["json.Marshal", " /* c */ json.Marshal "])
def test_go_parenthesized_standard_json_consumer_consumes_fields(call: str) -> None:
    unused, _ = _go_unused(Policy(), _json_code(call))
    assert unused == set()


def test_transparent_parenthesized_sequence_remains_rejected() -> None:
    parser = Parser(Grammar(tree_sitter_go.language()))
    tree = parser.parse(b"package main\nfunc main() { _ = (a, b) }\n")
    node = next(n for n in walk(tree.root_node) if n.type == "parenthesized_expression")
    assert GrammarNames().transparent(node) is None


def test_python_commented_parenthesized_dumps_reports_broad() -> None:
    code = "import json\ntext = (\n    # serialize\n    json.dumps\n)(42)\n"
    findings = _broad(code, Language.PYTHON, "value.py")
    assert len(findings) == 1
    assert "json.dumps" in findings[0].message


@pytest.mark.parametrize(
    ("language", "path"),
    [
        (Language.JAVASCRIPT, "data.js"),
        (Language.TYPESCRIPT, "data.ts"),
        (Language.TSX, "data.tsx"),
    ],
)
def test_javascript_family_commented_parenthesized_stringify_reports_broad(
    language: Language, path: str
) -> None:
    findings = _broad(_JSON_STRINGIFY, language, path)
    assert len(findings) == 1
    assert "JSON.stringify" in findings[0].message


@pytest.mark.parametrize(
    ("language", "path", "code", "identity"),
    [
        (
            Language.PYTHON,
            "value.py",
            "import json\ntext = (json.dumps)(42)\n",
            "json.dumps",
        ),
        (
            Language.JAVASCRIPT,
            "data.js",
            "export const data = (JSON.stringify)({a:1});",
            "JSON.stringify",
        ),
        (
            Language.TYPESCRIPT,
            "data.ts",
            "export const data = (JSON.stringify)({a:1});",
            "JSON.stringify",
        ),
        (
            Language.TSX,
            "data.tsx",
            "export const data = (JSON.stringify)({a:1});",
            "JSON.stringify",
        ),
    ],
)
def test_uncommented_parenthesized_callees_remain_recognized(
    language: Language, path: str, code: str, identity: str
) -> None:
    findings = _broad(code, language, path)
    assert len(findings) == 1
    assert identity in findings[0].message


@pytest.mark.parametrize(
    ("receiver", "method", "identity"),
    [
        ("new Gson()", "toJson", "com.google.gson.Gson.toJson"),
        ("(new Gson())", "toJson", "com.google.gson.Gson.toJson"),
        ("(gson)", "toJson", "com.google.gson.Gson.toJson"),
        ("( /* c */ gson)", "toJson", "com.google.gson.Gson.toJson"),
        (
            "new ObjectMapper()",
            "writeValueAsBytes",
            "com.fasterxml.jackson.databind.ObjectMapper.writeValueAsBytes",
        ),
        (
            "new ObjectMapper()",
            "writeValueAsString",
            "com.fasterxml.jackson.databind.ObjectMapper.writeValueAsString",
        ),
        (
            "(new ObjectMapper())",
            "writeValueAsBytes",
            "com.fasterxml.jackson.databind.ObjectMapper.writeValueAsBytes",
        ),
        (
            "(( /* c */ new ObjectMapper()))",
            "writeValueAsBytes",
            "com.fasterxml.jackson.databind.ObjectMapper.writeValueAsBytes",
        ),
        (
            "(( /* c */ new ObjectMapper()))",
            "writeValueAsString",
            "com.fasterxml.jackson.databind.ObjectMapper.writeValueAsString",
        ),
    ],
)
def test_java_parenthesized_serializer_receivers_report_broad(
    receiver: str, method: str, identity: str
) -> None:
    code = f"""import com.google.gson.Gson;
import com.fasterxml.jackson.databind.ObjectMapper;
class Codec {{
    void run(Gson gson, String x) throws Exception {{
        {receiver}.{method}(x);
    }}
}}
"""
    findings = _broad(code, Language.JAVA, "Codec.java")
    assert len(findings) == 1
    assert identity in findings[0].message


@pytest.mark.parametrize(
    "receiver",
    ["(new ObjectMapper())", "(( /* c */ new ObjectMapper()))", "(mapper)"],
)
def test_java_parenthesized_decoder_receivers_do_not_report_broad(receiver: str) -> None:
    code = f"""import com.fasterxml.jackson.databind.ObjectMapper;
class Value {{}}
class Codec {{
    void run(ObjectMapper mapper, String raw) throws Exception {{
        {receiver}.readValue(raw, Value.class);
    }}
}}
"""
    assert _broad(code, Language.JAVA, "Codec.java") == ()


@pytest.mark.parametrize("receiver", ["(new ObjectMapper())", "(( /* c */ new ObjectMapper()))"])
def test_java_parenthesized_decoder_keeps_encoder_finding_before_terminal_output(
    receiver: str,
) -> None:
    code = f"""import com.fasterxml.jackson.databind.ObjectMapper;
class Value {{}}
class Codec {{
    void run(ObjectMapper mapper, String x) throws Exception {{
        System.out.println({receiver}.readValue(mapper.writeValueAsString(x), Value.class));
    }}
}}
"""
    findings = _broad(code, Language.JAVA, "Codec.java")
    assert len(findings) == 1
    assert "writeValueAsString" in findings[0].message


def test_java_terminal_output_of_encoder_without_decoder_is_permitted() -> None:
    code = """import com.fasterxml.jackson.databind.ObjectMapper;
class Codec {
    void run(ObjectMapper mapper, String x) throws Exception {
        System.out.println(mapper.writeValueAsString(x));
    }
}
"""
    assert _broad(code, Language.JAVA, "Codec.java") == ()


@pytest.mark.parametrize("receiver", ["(new Gson())", "(( /* c */ new Gson()))"])
def test_java_parenthesized_gson_streaming_overload_is_not_reported(receiver: str) -> None:
    code = f"""import com.google.gson.Gson;
class JsonWriter {{}}
class Codec {{
    void run(String x, JsonWriter writer) {{ {receiver}.toJson(x, writer); }}
}}
"""
    assert _broad(code, Language.JAVA, "Codec.java") == ()
