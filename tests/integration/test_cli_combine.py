"""CLI binary combine regressions using synthetic files only."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pymupdf
import pytest
from PIL import Image
from typer.testing import CliRunner

import src.combine as combining
from src.cli_support.commands import app

runner = CliRunner()


def _pdf(path: Path, labels: list[str]) -> None:
    doc = pymupdf.open()
    try:
        for index, label in enumerate(labels):
            page = doc.new_page(width=240 + index * 20, height=320 + index * 10)
            page.insert_text((30, 50), label)
        path.write_bytes(doc.tobytes())
    finally:
        doc.close()


def test_pdf_order_duplicates_geometry_text_and_rendering(tmp_path: Path) -> None:
    first, second, output = (tmp_path / name for name in ("first.pdf", "second.pdf", "combined.pdf"))
    _pdf(first, ["first one", "first two"])
    _pdf(second, ["second one", "second two"])
    originals = [second.read_bytes(), first.read_bytes()]
    result = runner.invoke(app, ["combine", str(second), str(first), str(second), "-o", str(output)])
    assert result.exit_code == 0, result.output
    assert [second.read_bytes(), first.read_bytes()] == originals
    with pymupdf.open(output) as combined, pymupdf.open(second) as b, pymupdf.open(first) as a:
        expected = [b[0], b[1], a[0], a[1], b[0], b[1]]
        assert combined.page_count == len(expected)
        for page, source in zip(combined, expected):
            assert page.rect == source.rect
            assert page.mediabox == source.mediabox
            assert page.cropbox == source.cropbox
            assert page.rotation == source.rotation
            assert page.get_text() == source.get_text()
            assert page.get_pixmap(alpha=True).samples == source.get_pixmap(alpha=True).samples


@pytest.mark.parametrize("extension,border", [("png", 0), ("webp", 2)])
def test_ten_mixed_images_exact_pixels(tmp_path: Path, extension: str, border: int) -> None:
    suffixes = ["png", "bmp", "tiff", "jpeg", "webp", "gif", "png", "bmp", "tiff", "png"]
    sources = []
    expected = []
    for index, suffix in enumerate(suffixes):
        path = tmp_path / f"image{index}.{suffix}"
        image = Image.new("RGB", (index % 3 + 1, index % 2 + 1), (index * 20, 50, 100))
        if index == 5:
            image.save(path, save_all=True, append_images=[Image.new("RGB", image.size, "white")])
        elif index == 6:
            Image.new("RGBA", image.size, (20, 40, 60, 123)).save(path)
        else:
            image.save(path)
        with Image.open(path) as decoded:
            decoded.seek(0)
            expected.append(decoded.convert("RGBA"))
        sources.append(path)

    output = tmp_path / f"combined.{extension}"
    before = [path.read_bytes() for path in sources]
    result = runner.invoke(app, ["combine", *(str(path) for path in sources), "-o", str(output), "--format", extension, "--border", str(border)])
    assert result.exit_code == 0, result.output
    assert [path.read_bytes() for path in sources] == before
    width = sum(image.width for image in expected) + border * (len(expected) - 1)
    height = max(image.height for image in expected)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    x = 0
    for index, image in enumerate(expected):
        if index:
            if border:
                canvas.paste((0, 0, 0, 255), (x, 0, x + border, height))
            x += border
        canvas.paste(image, (x, 0))
        x += image.width
    with Image.open(output) as actual:
        assert actual.format == extension.upper()
        assert actual.size == canvas.size
        assert actual.convert("RGBA").tobytes() == canvas.tobytes()


def test_image_duplicate_order_and_default_format(tmp_path: Path) -> None:
    red, blue, output = (tmp_path / name for name in ("red.png", "blue.png", "out.webp"))
    Image.new("RGB", (1, 1), "red").save(red)
    Image.new("RGB", (1, 1), "blue").save(blue)
    result = runner.invoke(app, ["combine", str(blue), str(red), str(blue), "-o", str(output)])
    assert result.exit_code == 0, result.output
    with Image.open(output) as image:
        assert list(image.convert("RGBA").getdata()) == [(0, 0, 255, 255), (255, 0, 0, 255), (0, 0, 255, 255)]


@pytest.mark.parametrize(("format_args", "extension"), [([], "webp"), (["--format", "png"], "png"), (["--format", ".WEBP"], "webp")])
def test_extensionless_image_output(tmp_path: Path, format_args: list[str], extension: str) -> None:
    source = tmp_path / "source.png"
    Image.new("RGB", (1, 1), "red").save(source)
    output = tmp_path / "combined"
    result = runner.invoke(app, ["combine", str(source), str(source), "-o", str(output), *format_args])
    assert result.exit_code == 0, result.output
    assert not output.exists()
    with Image.open(tmp_path / f"combined.{extension}") as image:
        assert image.format == extension.upper()
        assert image.size == (2, 1)


@pytest.mark.parametrize("collision", ["existing", "input", "symlink"])
def test_extensionless_final_name_collision(tmp_path: Path, collision: str) -> None:
    source = tmp_path / "source.webp"
    Image.new("RGB", (1, 1), "red").save(source, lossless=True)
    output = tmp_path / ("source" if collision == "input" else "combined")
    final = output.with_suffix(".webp")
    if collision == "existing":
        final.write_bytes(b"existing")
    elif collision == "symlink":
        try:
            final.symlink_to(tmp_path / "missing.webp")
        except OSError as exc:
            pytest.skip(f"Creating symlinks is unavailable: {exc}")
    original = source.read_bytes()
    result = runner.invoke(app, ["combine", str(source), str(source), "-o", str(output)])
    assert result.exit_code != 0
    assert "already exists" in result.output or "same file" in result.output
    assert source.read_bytes() == original
    assert not output.exists()
    if collision == "existing":
        assert final.read_bytes() == b"existing"
    elif collision == "symlink":
        assert final.is_symlink()
        assert not (tmp_path / "missing.webp").exists()


def test_pdf_xmp_read_failure_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second, output = (tmp_path / name for name in ("first.pdf", "second.pdf", "combined.pdf"))
    _pdf(first, ["first"])
    _pdf(second, ["second"])
    originals = [first.read_bytes(), second.read_bytes()]

    def fail_xmp(_document: object) -> str:
        raise RuntimeError("synthetic XMP read failure")

    monkeypatch.setattr(pymupdf.Document, "get_xml_metadata", fail_xmp)
    result = runner.invoke(app, ["combine", str(first), str(second), "-o", str(output)])
    assert result.exit_code != 0
    assert "Could not read PDF XMP metadata" in result.output
    assert "synthetic XMP read failure" in result.output
    assert [first.read_bytes(), second.read_bytes()] == originals
    assert sorted(path.name for path in tmp_path.iterdir()) == ["first.pdf", "second.pdf"]


def test_extensionless_pdf_output_still_rejected(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    _pdf(source, ["first"])
    output = tmp_path / "combined"
    result = runner.invoke(app, ["combine", str(source), str(source), "-o", str(output), "--format", "pdf"])
    assert result.exit_code != 0
    assert "require a '.pdf' output path" in result.output
    assert not output.exists()
    assert not output.with_suffix(".pdf").exists()


def test_invalid_requests_and_no_clobber(tmp_path: Path) -> None:
    image = tmp_path / "input.png"
    Image.new("RGB", (1, 1), "red").save(image)
    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"not an image")
    pdf = tmp_path / "input.pdf"
    _pdf(pdf, ["one"])
    output = tmp_path / "out.png"
    original = image.read_bytes()
    cases = [
        ([str(image)], "at least two"),
        ([str(image), str(tmp_path / "missing.png")], "does not exist"),
        ([str(image), str(pdf)], "single family"),
        ([str(image), str(corrupt)], "decode"),
        ([str(image), str(image), "--format", "webp"], "conflicts"),
        ([str(image), str(image), "--border", "-1"], "non-negative"),
    ]
    for inputs, message in cases:
        result = runner.invoke(app, ["combine", *inputs, "-o", str(output)])
        assert result.exit_code != 0
        assert message in result.output
        assert not output.exists()
        assert image.read_bytes() == original
    output.write_bytes(b"existing")
    result = runner.invoke(app, ["combine", str(image), str(image), "-o", str(output)])
    assert result.exit_code != 0
    assert "already exists" in result.output
    assert output.read_bytes() == b"existing"
    result = runner.invoke(app, ["combine", str(image), str(image), "-o", str(image)])
    assert result.exit_code != 0
    assert image.read_bytes() == original
    assert sorted(path.name for path in tmp_path.iterdir()) == ["corrupt.png", "input.pdf", "input.png", "out.png"]


def test_encoder_failure_leaves_originals_and_no_partial_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second, output = (tmp_path / name for name in ("first.png", "second.png", "out.png"))
    Image.new("RGB", (1, 1), "red").save(first)
    Image.new("RGB", (1, 1), "blue").save(second)
    originals = [first.read_bytes(), second.read_bytes()]

    def fail_save(*args: object, **kwargs: object) -> None:
        raise OSError("synthetic encoder failure")

    monkeypatch.setattr(Image.Image, "save", fail_save)
    result = runner.invoke(app, ["combine", str(first), str(second), "-o", str(output)])
    assert result.exit_code != 0
    assert "synthetic encoder failure" in result.output
    assert [first.read_bytes(), second.read_bytes()] == originals
    assert sorted(path.name for path in tmp_path.iterdir()) == ["first.png", "second.png"]


def test_publication_collision_keeps_existing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first, output = tmp_path / "first.png", tmp_path / "out.png"
    Image.new("RGB", (1, 1), "red").save(first)
    publish = combining._publish_no_clobber

    def collide(temp: Path, destination: Path) -> None:
        destination.write_bytes(b"racing file")
        publish(temp, destination)

    monkeypatch.setattr(combining, "_publish_no_clobber", collide)
    result = runner.invoke(app, ["combine", str(first), str(first), "-o", str(output)])
    assert result.exit_code != 0
    assert "already exists" in result.output
    assert output.read_bytes() == b"racing file"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["first.png", "out.png"]


def test_existing_markdown_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr("src.cli_support.commands.count_raw_file_tokens", lambda *_: 1)
    monkeypatch.setattr("src.cli_support.commands.count_tokens", lambda *_: 1)
    first, second, output = (tmp_path / name for name in ("a.md", "b.md", "merged.md"))
    first.write_text("# Alpha\n", encoding="utf-8")
    second.write_text("# Beta\n", encoding="utf-8")
    result = runner.invoke(app, ["merge", str(first), str(second), "-o", str(output)])
    assert result.exit_code == 0, result.output
    text = output.read_text(encoding="utf-8")
    assert "=== FILE: a.md ===" in text and "# Alpha" in text
    assert "=== FILE: b.md ===" in text and "# Beta" in text
