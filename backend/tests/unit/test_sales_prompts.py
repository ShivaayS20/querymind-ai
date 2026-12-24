"""What the model is told about a sales_v1 file; the Olist prompts stay as they were."""

from datetime import date

from app.agent.context import build_context
from app.agent.prompts.classifier import build_messages
from app.metrics.engine import DatasetInfo, catalogue


def dataset(profile: str, **capabilities: str) -> DatasetInfo:
    return DatasetInfo(1, capabilities, (date(2025, 1, 1),), date(2025, 1, 1),
                       date(2025, 1, 31), "INR", profile)  # fmt: skip


def prompts(ds: DatasetInfo) -> str:
    messages = build_messages("Top products?", ds, catalogue(ds), None)
    return build_context(ds, None) + "".join(m.content for m in messages)


def test_sales_file_prompts_separate_products_from_categories() -> None:
    text = prompts(dataset("sales_v1", categories="present", regions="unknown"))
    assert "group by this column when the question asks about products" in text
    assert "single products or items is adhoc" in text
    assert "Brazilian" not in text
    assert "region: not recorded in this dataset; do not use" in text


def test_olist_prompts_do_not_mention_sales_files() -> None:
    text = prompts(dataset("olist_v1"))
    assert "Brazilian macro-region code" in text
    assert "product_id: product identifier" in text
    assert "single products or items" not in text
