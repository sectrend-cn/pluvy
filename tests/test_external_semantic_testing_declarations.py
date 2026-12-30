"""Validate test-framework external semantic declarations, keys and liveness warnings."""

from collections.abc import Callable
from types import MappingProxyType

import pytest
from pydantic import ValidationError

from pluvy.external_semantics import declarations as declarations_module
from pluvy.external_semantics.catalog import ExternalSemanticCatalog
from pluvy.external_semantics.declarations import (
    AnnotationSuppression,
    AssertionApi,
    CommentSuppression,
    ConfiguredExternalProfile,
    ExpectationApi,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
    RaisesApi,
)
from pluvy.external_semantics.selection import DeclarationKey, ExternalSemantics
from pluvy.external_semantics.views import LanguageExternalSemantics
from pluvy.policy.models import Policy
from pluvy.policy.validation import external_semantics_warnings
from pluvy.source import Language

_ORIGIN = "external_semantics/custom.json"


def _builtin_ids() -> tuple[str, ...]:
    return tuple(profile.id for profile in ExternalSemanticCatalog.builtin().profiles)


def _profile(
    identifier: str,
    declarations: tuple[ExternalDeclaration, ...],
    *,
    origin: str | None = _ORIGIN,
    language: str = "java",
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=(language,),
            declarations=declarations,
        ),
        origin=origin,
    )


def _policy(profiles: tuple[ConfiguredExternalProfile, ...] = ()) -> Policy:
    return Policy(
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=_builtin_ids(),
            profiles=profiles,
        )
    )


def _semantics_error(policy: Policy) -> str:
    try:
        semantics = ExternalSemantics.from_policy(policy)
    except ValueError as error:
        return str(error)
    raise AssertionError(f"expected external semantic failure, got {semantics!r}")


@pytest.mark.parametrize(
    "decorator",
    (
        "pytest.fixture",
        "Test",
        "org.junit.jupiter.api.Test",
        "a.b_c",
        "$a._$1",
    ),
)
def test_annotation_names_accept_qualified_identifiers(decorator: str) -> None:
    declaration = declarations_module.TestDecoratorExclusion(decorator=decorator)
    assert declaration.decorator == decorator


@pytest.mark.parametrize(
    "decorator",
    (
        "",
        " ",
        "a b",
        ".a",
        "a.",
        "a..b",
        "a.*",
        "a?",
        "a:b",
        "a::b",
        "a/b",
        "1a",
        "a.1b",
        "测试",
    ),
)
def test_annotation_names_reject_non_identifier_spellings(decorator: str) -> None:
    with pytest.raises(ValidationError):
        declarations_module.TestDecoratorExclusion(decorator=decorator)


@pytest.mark.parametrize(
    "call",
    (
        "raises",
        "pytest.raises",
        "a::b",
        "a.b::c",
        "k8s.io/foo.Bar",
        "a-b.c$d",
    ),
)
def test_api_names_accept_dot_and_double_colon_spellings(call: str) -> None:
    declaration = RaisesApi(call=call)
    assert declaration.call == call


@pytest.mark.parametrize(
    "call",
    (
        "",
        " ",
        "a b",
        "a\tb",
        "a.*",
        "a.?",
        "a.[b]",
        ".a",
        "a.",
        "a..b",
        "a::",
        "::a",
        "a:::b",
        "a:b",
        "a.:b",
        "a::.b",
    ),
)
def test_api_names_reject_empty_segments_wildcards_and_stray_colons(call: str) -> None:
    with pytest.raises(ValidationError):
        RaisesApi(call=call)


@pytest.mark.parametrize("path", ("test", "crate::test", "a::b::c", "_a::$b"))
def test_rust_path_names_accept_identifier_segments(path: str) -> None:
    declaration = declarations_module.TestAttribute(path=path)
    assert declaration.path == path


@pytest.mark.parametrize(
    "path",
    (
        "",
        " ",
        "a b",
        "::test",
        "test::",
        "a:::b",
        "a:b",
        "a.b",
        "a::*",
        "a::?",
        "a::[b]",
        "1a",
        "a::1b",
        "测试",
    ),
)
def test_rust_path_names_reject_leading_double_colon_and_non_identifiers(path: str) -> None:
    with pytest.raises(ValidationError):
        declarations_module.TestAttribute(path=path)


@pytest.mark.parametrize("suffix", ("-line", "-next-line", "x", "A1-2"))
def test_literal_suffixes_accept_nonempty_ascii_literals(suffix: str) -> None:
    declaration = CommentSuppression(marker="lint", suffixes=(suffix,))
    assert declaration.suffixes == (suffix,)


@pytest.mark.parametrize(
    "suffix",
    ("", "_x", "a.b", "a b", "a*", "a?", "a/", "a:b", "a_b", "é"),
)
def test_literal_suffixes_reject_regex_metacharacters_and_non_ascii(suffix: str) -> None:
    with pytest.raises(ValidationError):
        CommentSuppression(marker="lint", suffixes=(suffix,))


def test_test_declarations_construct_with_typed_defaults() -> None:
    annotation = declarations_module.TestAnnotation(annotation="pkg.Test")
    exclusion = declarations_module.TestDecoratorExclusion(decorator="pytest.fixture")
    call = declarations_module.TestCallDeclaration(call="it")
    attribute = declarations_module.TestAttribute(path="crate::test")
    assertion = AssertionApi(owner="org.junit.jupiter.api.Assertions", message_position="last")
    raises = RaisesApi(call="pytest.raises")
    expectation = ExpectationApi(factory="expectCustom")
    assert (annotation.kind, annotation.evidence) == ("test_annotation", "resolved")
    assert (exclusion.kind, exclusion.evidence) == ("test_decorator_exclusion", "simple_name")
    assert (call.kind, call.evidence) == ("test_call_declaration", "global")
    assert (attribute.kind, attribute.evidence) == ("test_attribute", "path")
    assert (assertion.kind, assertion.evidence, assertion.argument_count) == (
        "assertion_api",
        "resolved",
        3,
    )
    assert assertion.message_position == "last"
    assert (raises.kind, raises.evidence) == ("raises_api", "member_name")
    assert (
        expectation.kind,
        expectation.factory_evidence,
        expectation.matcher_evidence,
    ) == ("expectation_api", "global", "member_name")
    assert (
        expectation.equality_matchers,
        expectation.always_true_matchers,
        expectation.negated_throw_matchers,
        expectation.snapshot_matchers,
    ) == ((), (), (), ())


@pytest.mark.parametrize(
    "payload",
    (
        '{"kind":"assertion_api","owner":"a.Assert","message_position":"middle"}',
        '{"kind":"assertion_api","owner":"a.Assert","message_position":"last","argument_count":2}',
        '{"kind":"assertion_api","owner":"a.Assert","message_position":"last","argument_count":3.0}',
        '{"kind":"assertion_api","owner":"a.Assert","message_position":"last","argument_count":true}',
        '{"kind":"assertion_api","owner":"a.Assert","message_position":"last","argument_count":"3"}',
        '{"kind":"assertion_api","owner":"a.Assert","message_position":"last","argument_count":4}',
        '{"kind":"test_attribute","path":"a::test","evidence":"path_and_suffix"}',
        '{"kind":"raises_api","call":"a.raises","evidence":"resolved"}',
        '{"kind":"test_call_declaration","call":"it","evidence":"member"}',
    ),
)
def test_test_declarations_reject_fixed_literal_variants(payload: str) -> None:
    with pytest.raises(ValidationError):
        ExternalProfile.model_validate_json(
            '{"schema_version":1,"id":"fixed","languages":["java"],"declarations":['
            + payload
            + "]}"
        )


@pytest.mark.parametrize(
    "arguments",
    (
        "",
        ',"argument_count":3',
    ),
)
def test_assertion_api_accepts_required_integer_argument_count(arguments: str) -> None:
    profile = ExternalProfile.model_validate_json(
        '{"schema_version":1,"id":"assertion","languages":["java"],"declarations":['
        '{"kind":"assertion_api","owner":"pkg.Assert","message_position":"last"'
        f"{arguments}}}]}}"
    )
    declaration = profile.declarations[0]
    assert isinstance(declaration, AssertionApi)
    assert declaration.argument_count == 3


def test_profile_parses_mixed_test_declaration_kinds() -> None:
    profile = ExternalProfile.model_validate_json(
        '{"schema_version":1,"id":"test-kinds","languages":["java"],"declarations":['
        '{"kind":"test_annotation","annotation":"pkg.Test"},'
        '{"kind":"test_decorator_exclusion","decorator":"pkg.Fixture"},'
        '{"kind":"test_call_declaration","call":"it"},'
        '{"kind":"test_attribute","path":"pkg::test","evidence":"suffix"},'
        '{"kind":"assertion_api","owner":"pkg.Assert","message_position":"first"},'
        '{"kind":"raises_api","call":"pkg.raises"},'
        '{"kind":"expectation_api","factory":"expectCustom"}]}'
    )
    assert [declaration.kind for declaration in profile.declarations] == [
        "test_annotation",
        "test_decorator_exclusion",
        "test_call_declaration",
        "test_attribute",
        "assertion_api",
        "raises_api",
        "expectation_api",
    ]


@pytest.mark.parametrize("annotation", ("Test", "_PrivateTest", "test"))
def test_resolved_test_annotations_reject_simple_names(annotation: str) -> None:
    with pytest.raises(ValidationError):
        declarations_module.TestAnnotation(annotation=annotation)
    simple = declarations_module.TestAnnotation(annotation=annotation, evidence="simple_name")
    assert (simple.annotation, simple.evidence) == (annotation, "simple_name")


@pytest.mark.parametrize(
    ("equality", "always_true", "negated_throw", "snapshot"),
    (
        (("same", "same"), (), (), ()),
        ((), ("same", "same"), (), ()),
        ((), (), ("same", "same"), ()),
        ((), (), (), ("same", "same")),
        (("same",), ("same",), (), ()),
        (("same",), (), ("same",), ()),
        (("same",), (), (), ("same",)),
        ((), ("same",), ("same",), ()),
        ((), ("same",), (), ("same",)),
        ((), (), ("same",), ("same",)),
    ),
)
def test_expectation_matchers_reject_internal_and_cross_class_duplicates(
    equality: tuple[str, ...],
    always_true: tuple[str, ...],
    negated_throw: tuple[str, ...],
    snapshot: tuple[str, ...],
) -> None:
    with pytest.raises(ValidationError):
        ExpectationApi(
            factory="expectCustom",
            equality_matchers=equality,
            always_true_matchers=always_true,
            negated_throw_matchers=negated_throw,
            snapshot_matchers=snapshot,
        )


def test_expectation_matchers_accept_disjoint_classes() -> None:
    expectation = ExpectationApi(
        factory="expectCustom",
        equality_matchers=("toBe", "toEqual"),
        always_true_matchers=("toBeDefined",),
        negated_throw_matchers=("toThrow",),
        snapshot_matchers=("toMatchInlineSnapshot", "toMatchSnapshot"),
    )
    assert expectation.equality_matchers == ("toBe", "toEqual")
    assert expectation.always_true_matchers == ("toBeDefined",)
    assert expectation.negated_throw_matchers == ("toThrow",)
    assert expectation.snapshot_matchers == ("toMatchInlineSnapshot", "toMatchSnapshot")


@pytest.mark.parametrize(
    ("first", "second", "identity"),
    (
        (
            declarations_module.TestAnnotation(annotation="pkg.Test", evidence="resolved"),
            declarations_module.TestAnnotation(annotation="pkg.Test", evidence="resolved"),
            "pkg.Test",
        ),
        (
            declarations_module.TestAnnotation(annotation="other.Test", evidence="simple_name"),
            declarations_module.TestAnnotation(annotation="Test", evidence="simple_name"),
            "Test",
        ),
        (
            declarations_module.TestDecoratorExclusion(decorator="pytest.fixture"),
            declarations_module.TestDecoratorExclusion(decorator="fixture"),
            "fixture",
        ),
        (
            declarations_module.TestCallDeclaration(call="customIt"),
            declarations_module.TestCallDeclaration(call="customIt"),
            "customIt",
        ),
        (
            declarations_module.TestAttribute(path="keeps::test", evidence="path"),
            declarations_module.TestAttribute(path="keeps::test", evidence="path"),
            "keeps::test",
        ),
        (
            AssertionApi(owner="pkg.Assertions", message_position="last"),
            AssertionApi(owner="pkg.Assertions", message_position="first"),
            "pkg.Assertions",
        ),
        (RaisesApi(call="pytest.raises"), RaisesApi(call="raises"), "raises"),
        (RaisesApi(call="pkg::raises"), RaisesApi(call="pkg.raises"), "raises"),
        (
            ExpectationApi(factory="expectCustom", equality_matchers=("a",)),
            ExpectationApi(factory="expectCustom", equality_matchers=("b",)),
            "expectCustom",
        ),
    ),
)
def test_conflicting_test_declarations_fail_closed(
    first: ExternalDeclaration,
    second: ExternalDeclaration,
    identity: str,
) -> None:
    policy = _policy(
        (
            _profile("first", (first,), origin="external_semantics/first.json"),
            _profile("second", (second,), origin="external_semantics/second.json"),
        )
    )
    assert _semantics_error(policy) == (
        f"Conflicting external semantic declaration for java: {identity}"
    )


@pytest.mark.parametrize(
    ("declaration", "present"),
    (
        (
            declarations_module.TestAnnotation(annotation="pkg.Test"),
            lambda view: "pkg.Test" in view.test_annotations,
        ),
        (
            declarations_module.TestDecoratorExclusion(decorator="pkg.fixture"),
            lambda view: "fixture" in view.test_decorator_exclusions,
        ),
        (
            declarations_module.TestCallDeclaration(call="customIt"),
            lambda view: "customIt" in view.test_call_declarations,
        ),
        (
            declarations_module.TestAttribute(path="pkg::test", evidence="suffix"),
            lambda view: "pkg::test" in view.test_attribute_suffixes,
        ),
        (
            AssertionApi(owner="pkg.Assert", message_position="first"),
            lambda view: "pkg.Assert" in view.assertion_apis,
        ),
        (
            RaisesApi(call="pkg::raises"),
            lambda view: "raises" in view.raises_apis,
        ),
        (
            ExpectationApi(factory="expectCustom"),
            lambda view: "expectCustom" in view.expectation_apis,
        ),
    ),
)
def test_test_declaration_conflicts_stay_isolated_by_language(
    declaration: ExternalDeclaration,
    present: Callable[[LanguageExternalSemantics], bool],
) -> None:
    policy = _policy(
        (
            _profile("java-profile", (declaration,), language="java"),
            _profile("python-profile", (declaration,), language="python"),
        )
    )
    semantics = ExternalSemantics.from_policy(policy)
    assert present(semantics.for_language(Language.JAVA))
    assert present(semantics.for_language(Language.PYTHON))


def test_test_attribute_path_and_suffix_indexes_are_separate() -> None:
    declarations = (
        declarations_module.TestAttribute(path="keeps::test", evidence="path"),
        declarations_module.TestAttribute(path="keeps::test", evidence="suffix"),
    )
    view = ExternalSemantics.from_policy(
        _policy((_profile("attributes", declarations),))
    ).for_language(Language.JAVA)
    assert set(view.test_attributes) == {"keeps::test"}
    assert set(view.test_attribute_suffixes) == {"keeps::test"}
    assert view.test_attributes["keeps::test"].declaration.evidence == "path"
    assert view.test_attribute_suffixes["keeps::test"].declaration.evidence == "suffix"
    assert view.test_attributes["keeps::test"].key == (_ORIGIN, "attributes", 0)
    assert view.test_attribute_suffixes["keeps::test"].key == (_ORIGIN, "attributes", 1)


def test_test_annotation_resolved_and_simple_name_indexes_are_separate() -> None:
    declarations = (
        declarations_module.TestAnnotation(annotation="pkg.Test", evidence="resolved"),
        declarations_module.TestAnnotation(annotation="other.Test", evidence="simple_name"),
    )
    view = ExternalSemantics.from_policy(
        _policy((_profile("annotations", declarations),))
    ).for_language(Language.JAVA)
    assert set(view.test_annotations) == {"pkg.Test"}
    assert set(view.test_annotation_names) == {"Test"}
    assert view.test_annotations["pkg.Test"].declaration.annotation == "pkg.Test"
    assert view.test_annotation_names["Test"].declaration.annotation == "other.Test"
    assert view.test_annotations["pkg.Test"].key == (_ORIGIN, "annotations", 0)
    assert view.test_annotation_names["Test"].key == (_ORIGIN, "annotations", 1)


def test_custom_test_declaration_indexes_use_declared_keys() -> None:
    declarations: tuple[ExternalDeclaration, ...] = (
        declarations_module.TestAnnotation(annotation="pkg.TestA"),
        declarations_module.TestAnnotation(annotation="mod.TestB", evidence="simple_name"),
        declarations_module.TestDecoratorExclusion(decorator="pkg.fixture"),
        declarations_module.TestCallDeclaration(call="customIt"),
        declarations_module.TestAttribute(path="pkg::custom_path", evidence="path"),
        declarations_module.TestAttribute(path="pkg::custom_test", evidence="suffix"),
        AssertionApi(owner="pkg.Assertions", message_position="first"),
        RaisesApi(call="pkg::custom_raises"),
        ExpectationApi(factory="expectCustom"),
    )
    view = ExternalSemantics.from_policy(
        _policy((_profile("indexed", declarations),))
    ).for_language(Language.JAVA)
    assert set(view.test_annotations) == {"pkg.TestA"}
    assert set(view.test_annotation_names) == {"TestB"}
    assert set(view.test_decorator_exclusions) == {"fixture"}
    assert set(view.test_call_declarations) == {"customIt"}
    assert set(view.test_attributes) == {"pkg::custom_path"}
    assert set(view.test_attribute_suffixes) == {"pkg::custom_test"}
    assert set(view.assertion_apis) == {"pkg.Assertions"}
    assert set(view.raises_apis) == {"custom_raises"}
    assert set(view.expectation_apis) == {"expectCustom"}
    entries = (
        view.test_annotations["pkg.TestA"],
        view.test_annotation_names["TestB"],
        view.test_decorator_exclusions["fixture"],
        view.test_call_declarations["customIt"],
        view.test_attributes["pkg::custom_path"],
        view.test_attribute_suffixes["pkg::custom_test"],
        view.assertion_apis["pkg.Assertions"],
        view.raises_apis["custom_raises"],
        view.expectation_apis["expectCustom"],
    )
    expected_keys: list[DeclarationKey] = [
        (_ORIGIN, "indexed", index) for index in range(len(entries))
    ]
    assert [entry.key for entry in entries] == expected_keys
    assert all(entry.key is not None for entry in entries)


def test_test_declaration_indexes_are_immutable_mappings_and_tuples() -> None:
    view = ExternalSemantics.from_policy(
        _policy(
            (_profile("indexed", (declarations_module.TestAnnotation(annotation="pkg.Test"),)),)
        )
    ).for_language(Language.JAVA)
    mappings = (
        view.test_annotations,
        view.test_annotation_names,
        view.test_decorator_exclusions,
        view.test_call_declarations,
        view.test_attributes,
        view.test_attribute_suffixes,
        view.assertion_apis,
        view.raises_apis,
        view.expectation_apis,
        view.annotation_suppressions,
        view.annotation_suppression_names,
    )
    assert all(isinstance(index, MappingProxyType) for index in mappings)
    assert isinstance(view.comment_suppressions, tuple)
    assert isinstance(view.disabled_type_comment_suppressions, tuple)


@pytest.mark.parametrize(
    ("declaration", "identity"),
    (
        (declarations_module.TestAnnotation(annotation="pkg.Test"), "pkg.Test"),
        (declarations_module.TestDecoratorExclusion(decorator="pkg.fixture"), "pkg.fixture"),
        (declarations_module.TestCallDeclaration(call="customIt"), "customIt"),
        (declarations_module.TestAttribute(path="pkg::test"), "pkg::test"),
        (AssertionApi(owner="pkg.Assertions", message_position="last"), "pkg.Assertions"),
        (RaisesApi(call="pkg.raises"), "pkg.raises"),
        (ExpectationApi(factory="expectCustom"), "expectCustom"),
        (CommentSuppression(marker="noqa"), "noqa"),
        (AnnotationSuppression(annotation="pkg.Suppress"), "pkg.Suppress"),
    ),
)
def test_external_semantics_warnings_describe_new_declaration_identities(
    declaration: ExternalDeclaration,
    identity: str,
) -> None:
    policy = _policy((_profile("custom", (declaration,)),))
    warnings = external_semantics_warnings(policy, frozenset())
    assert len(warnings) == 1
    warning = warnings[0]
    assert (warning.rule, warning.path, warning.line, warning.column) == (
        "policy.external_semantics",
        _ORIGIN,
        1,
        1,
    )
    assert (warning.severity, warning.scope) == ("warning", "file")
    assert warning.message == (
        f"external semantic declaration {declaration.kind} {identity!r} in profile 'custom' "
        "matches no selected source syntax"
    )
