"""local, strict tool output contracts, independent of the LLM."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .current_time import CurrentTimeResult
from .calculator import MAX_MAGNITUDE

PositiveInt = Annotated[int, Field(gt=0)]
NonNegativeInt = Annotated[int, Field(ge=0)]
NonEmpty = Annotated[str, Field(min_length=1)]
ToolName = Literal["knowledge_base_search", "course_info", "calculator", "current_time"]
QueryType = Literal["overview", "textbook", "coverage", "chapters"]


class OutputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class SearchHit(OutputModel):
    # Retrieval metadata may be extended independently.
    # Keep all extensions in the original result, but validate known fields.
    model_config = ConfigDict(extra="allow", strict=True, allow_inf_nan=False)
    chunk_id: NonEmpty
    text: NonEmpty
    chunk_type: Literal["body_text", "visual_asset"]
    chapter_no: PositiveInt
    chapter_title: NonEmpty
    section_id: NonEmpty
    section_title: NonEmpty
    source_title: NonEmpty
    source_file: NonEmpty
    content_hash: NonEmpty
    printed_pages: list[PositiveInt] = Field(min_length=1)
    printed_page_start: PositiveInt
    printed_page_end: PositiveInt
    pdf_file_page_indices: list[NonNegativeInt]
    source_page_ids: list[str]
    contains_formula: bool
    rag_ready: bool
    review_status: str
    doc_id: str | None = None
    chunk_idx: NonNegativeInt | None = None
    index_collection: str | None = None
    source_author: str | None = None
    source_pdf_sha256: str | None = None
    cross_page_continuation: bool | None = None
    asset_id: str | None = None
    asset_type: str | None = None
    asset_no: str | None = None
    image_path: str | None = None
    label: str | None = None
    retrieval_method: str | None = None
    cosine_distance: float | None = None
    similarity: float | None = None
    dense_rank: PositiveInt | None = None
    is_context_expansion: bool | None = None
    context_source_chunk_ids: list[str] | None = None
    context_offset: int | None = None
    comparison_term: str | None = None
    comparison_query: str | None = None
    comparison_rank: PositiveInt | None = None
    comparison_terms_matched: list[str] | None = None

    @model_validator(mode="after")
    def validate_provenance(self):
        if (self.printed_pages != sorted(set(self.printed_pages))
                or self.printed_page_start != self.printed_pages[0]
                or self.printed_page_end != self.printed_pages[-1]):
            raise ValueError("inconsistent printed pages")
        if self.chunk_type == "visual_asset" and not all(
            (self.asset_id, self.asset_type, self.asset_no, self.image_path)
        ):
            raise ValueError("missing visual asset metadata")
        return self


class QuerySupportCheck(OutputModel):
    # Allow additional diagnostics from retrieval upgrades.
    model_config = ConfigDict(extra="allow", strict=True, allow_inf_nan=False)
    applied: bool
    blocked: bool
    technical_anchors: list[str]
    matched_anchors: list[str]
    missing_anchors: list[str]
    available: bool | None = None
    accepted_corpus_records: NonNegativeInt | None = None
    reason: str | None = None


class SearchResult(OutputModel):
    # Allow additive retrieval diagnostics, not missing core fields.
    model_config = ConfigDict(extra="allow", strict=True, allow_inf_nan=False)
    query: NonEmpty
    result_count: NonNegativeInt
    hits: list[SearchHit]
    requested_asset_numbers: list[str]
    missing_asset_numbers: list[str]
    query_support_check: QuerySupportCheck
    note: str

    @model_validator(mode="after")
    def validate_counts(self):
        if self.result_count != len(self.hits):
            raise ValueError("inconsistent result count")
        found = {hit.asset_no for hit in self.hits}
        expected_missing = [no for no in self.requested_asset_numbers if no not in found]
        if self.missing_asset_numbers != expected_missing:
            raise ValueError("inconsistent missing assets")
        return self


class TextbookInfo(OutputModel):
    title: NonEmpty
    authors: list[NonEmpty]


class CourseCoverage(OutputModel):
    planned_chapters: list[PositiveInt]
    initial_validation_chapters: list[PositiveInt]
    accepted_corpus_chapters: list[PositiveInt]
    not_yet_in_corpus: list[PositiveInt]
    note: str


class ChapterInfo(OutputModel):
    chapter_no: PositiveInt
    chapter_title: NonEmpty


class CourseInfoResult(OutputModel):
    source: NonEmpty
    query_type: QueryType
    course_name: NonEmpty
    textbook: TextbookInfo | None = None
    coverage: CourseCoverage | None = None
    chapters: list[ChapterInfo] | None = None

    @model_validator(mode="after")
    def validate_query_type(self):
        required = {
            "overview": {"textbook", "coverage", "chapters"},
            "textbook": {"textbook"},
            "coverage": {"coverage"},
            "chapters": {"coverage", "chapters"},
        }[self.query_type]
        fields = {"textbook", "coverage", "chapters"}
        if (self.model_fields_set & fields != required
                or any(getattr(self, field) is None for field in required)):
            raise ValueError("inconsistent course info query type")
        return self


class CalculatorResult(OutputModel):
    expression: NonEmpty
    normalized_expression: NonEmpty
    result: int | float
    note: str

    @model_validator(mode="after")
    def validate_magnitude(self):
        if abs(self.result) > MAX_MAGNITUDE:
            raise ValueError("result out of range")
        return self


class ToolErrorInfo(OutputModel):
    code: NonEmpty
    message: NonEmpty


class ToolErrorEnvelope(OutputModel):
    ok: Literal[False]
    tool_name: Literal["knowledge_base_search", "course_info", "calculator", "current_time", "unknown"]
    data: None
    error: ToolErrorInfo


class ToolSuccessEnvelope(OutputModel):
    ok: Literal[True]
    tool_name: ToolName
    data: dict
    error: None


OUTPUT_MODELS = {
    "knowledge_base_search": SearchResult,
    "course_info": CourseInfoResult,
    "calculator": CalculatorResult,
    "current_time": CurrentTimeResult,
}


def tool_output_specs() -> dict:
    """Data schemas and shared response envelopes, separate from LLM input specs."""
    return {
        "tools": {name: model.model_json_schema() for name, model in OUTPUT_MODELS.items()},
        "success_envelope": ToolSuccessEnvelope.model_json_schema(),
        "error_envelope": ToolErrorEnvelope.model_json_schema(),
    }


def validate_tool_output(name: str, args, output: dict) -> None:
    """Check without replacing, reserializing, or coercing any returned evidence."""
    ToolSuccessEnvelope.model_validate(output)
    data = output["data"]
    result = OUTPUT_MODELS[name].model_validate(data)
    argument_name = {
        "knowledge_base_search": "query",
        "course_info": "query_type",
        "calculator": "expression",
        "current_time": "timezone",
    }[name]
    if getattr(result, argument_name) != getattr(args, argument_name):
        raise ValueError("tool output does not match input")
