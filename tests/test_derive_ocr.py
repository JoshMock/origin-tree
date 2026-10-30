"""The script that derives review-text from ALTO, and the check that reads a broken file.

Both halves exist because of how the review check fails when its input is wrong: it
does not crash, it goes quiet. An ALTO version the parser does not know yields an
empty text file, and the check then reports that the page never names the subject -
a finding that points at the review file rather than at the parser. A malformed
review file, by contrast, used to take the whole check down with a traceback that
named no file.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import derive_ocr  # noqa: E402

ALTO_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<alto xmlns="{namespace}">
  <Layout>
    <Page>
      <PrintSpace>
        <TextBlock>
          <TextLine><String CONTENT="Col. William P. Waugh"/></TextLine>
          <TextLine><String CONTENT="died at his residence."/></TextLine>
        </TextBlock>
        <TextBlock/>
        <TextBlock>
          <TextLine><String CONTENT="A second block."/></TextLine>
        </TextBlock>
      </PrintSpace>
    </Page>
  </Layout>
</alto>
"""


@pytest.mark.parametrize("version", ["v2", "v3", "v4"])
def test_every_alto_namespace_version_is_read(version: str) -> None:
    """A parser pinned to ns-v2 returns nothing for ns-v3, silently.

    Measured by review 2026-10-30. The failure is not a crash: it is an empty page,
    which the review check reports as a page that never names the subject, pointing
    the reader at the wrong file.
    """
    alto = ALTO_TEMPLATE.format(namespace=f"http://www.loc.gov/standards/alto/ns-{version}#")
    text = derive_ocr.text_by_block(alto.encode("utf-8"))
    assert "Col. William P. Waugh" in text
    assert "A second block." in text


def test_a_block_with_no_lines_is_skipped_rather_than_joined() -> None:
    alto = ALTO_TEMPLATE.format(namespace="http://www.loc.gov/standards/alto/ns-v2#")
    assert derive_ocr.text_by_block(alto.encode("utf-8")).count("\n\n") == 1


def test_blocks_keep_the_ocr_order() -> None:
    """The interleaved order is the thing the review rule is about, so it is preserved."""
    alto = ALTO_TEMPLATE.format(namespace="http://www.loc.gov/standards/alto/ns-v2#")
    text = derive_ocr.text_by_block(alto.encode("utf-8"))
    assert text.index("Waugh") < text.index("A second block.")


def test_an_alto_with_no_text_is_refused_rather_than_written(tmp_path: Path) -> None:
    """An empty derivation would read as a page that never names the subject."""
    review = tmp_path / "page.yaml"
    review.write_text(
        'page:\n  ocr_source: "https://example.invalid/empty.xml"\n', encoding="utf-8"
    )

    def fake_fetch(_url: str) -> bytes:
        return (
            b'<?xml version="1.0"?><alto xmlns="http://www.loc.gov/standards/alto/ns-v2#">'
            b"<Layout><Page><PrintSpace><TextBlock/></PrintSpace></Page></Layout></alto>"
        )

    original = derive_ocr.fetch
    derive_ocr.fetch = fake_fetch
    try:
        with pytest.raises(SystemExit):
            derive_ocr.derive(review, tmp_path / "out")
    finally:
        derive_ocr.fetch = original


def test_the_recorded_format_is_the_version_that_was_read() -> None:
    """A meta file that hard-codes v2 is wrong about its own input on a v3 page."""
    for version in ("v2", "v3", "v4"):
        alto = ALTO_TEMPLATE.format(namespace=f"http://www.loc.gov/standards/alto/ns-{version}#")
        assert derive_ocr.alto_version(alto.encode("utf-8")) == version
    assert derive_ocr.alto_version(b"<alto/>") == "unknown"


def test_a_review_file_with_no_ocr_source_is_refused(tmp_path: Path) -> None:
    review = tmp_path / "page.yaml"
    review.write_text("page:\n  title: nothing to fetch\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        derive_ocr.page_source(review)
