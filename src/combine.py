"""Binary document and image combining without Markdown conversion.

The public entry points are:

``plan_combine``
    Validate arguments, paths, families and output formats without writing.

``combine_pdfs``
    Combine validated PDF plans into one complete output file, preserving
    page order and geometry. Publication is no-clobber and all-or-nothing.

``combine``
    Dispatch a validated PDF or image plan.

This module intentionally does not tokenize, convert to Markdown, rasterize
PDF pages, or extract PDF text. It also does not certify an input PDF as safe
to open; it only rejects preservation cases it cannot reproduce faithfully.
"""

from __future__ import annotations

import math
import os
import re
import stat
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .deps import require

#: Supported input suffix sets. Suffixes are compared case-insensitively.
PDF_SUFFIXES = frozenset({".pdf"})
IMAGE_SUFFIXES = frozenset({".bmp", ".gif", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"})

#: Image output formats supported by the lossless image handoff.
LOSSLESS_IMAGE_FORMATS = ("webp", "png")
DEFAULT_IMAGE_FORMAT = "webp"
MAX_IMAGE_INPUTS = 64
MAX_IMAGE_PIXELS = 40_000_000
MAX_TOTAL_IMAGE_PIXELS = 64_000_000
MAX_CANVAS_PIXELS = 64_000_000
MAX_WEBP_DIMENSION = 16_383
_IMAGE_FORMATS = {"BMP", "GIF", "JPEG", "PNG", "TIFF", "WEBP"}

#: PDF names that represent active content, forms, signatures, links,
#: attachments, outlines, or document-level features this combiner cannot
#: preserve. Finding any of these rejects the input explicitly.
_FORBIDDEN_PDF_NAME = re.compile(
    r"/(JavaScript|JS|Launch|EmbeddedFiles|EF|AF|XFA|RichMedia|AA|OpenAction|"
    r"AcroForm|Outlines|SigFlags|Sig|ByteRange|Perms|DocMDP|UR3|Link|Widget|"
    r"URI|GoToR|GoToE|SubmitForm|ImportData|ResetForm|Rendition|Movie|Sound|"
    r"Screen|3D|Collection|FileAttachment|Encrypt|PageLabels|StructTreeRoot|"
    r"OCProperties|Threads|Dests)(?![A-Za-z0-9#._-])"
)

_METADATA_FIELDS = ("title", "author", "subject", "keywords", "creator", "producer", "creationDate", "modDate", "trapped")


class CombineError(ValueError):
    """Raised when a combine request is invalid or cannot be completed safely."""


@dataclass(frozen=True)
class CombinePlan:
    """Validated combine request.

    ``inputs`` preserves the caller's argument order and duplicates as
    resolved absolute paths. ``output`` has a resolved absolute parent and
    the original destination leaf, which did not exist when the plan was
    created. ``output_format`` is ``"pdf"`` for PDF plans, or one of
    :data:`LOSSLESS_IMAGE_FORMATS` for image plans.
    """

    inputs: tuple[Path, ...]
    output: Path
    family: Literal["pdf", "image"]
    output_format: str
    border: int = 0


def _normalized_key(path: Path) -> str:
    """Return a case-normalized, symlink-resolved comparison key."""
    return os.path.normcase(str(path.resolve(strict=False)))


def _paths_alias(first: Path, second: Path) -> bool:
    if _normalized_key(first) == _normalized_key(second):
        return True
    try:
        if first.exists() and second.exists() and os.path.samefile(first, second):
            return True
    except OSError:
        pass
    return False


def _require_available_output(output: Path, inputs: Sequence[Path]) -> None:
    if os.path.lexists(output) and not output.exists():
        raise CombineError(f"Output path '{output}' already exists; refusing to overwrite it.")
    for source in inputs:
        if _paths_alias(source, output):
            raise CombineError(f"Output path '{output}' must not be the same file as input '{source}'.")
    if os.path.lexists(output):
        raise CombineError(f"Output path '{output}' already exists; refusing to overwrite it.")
    parent = output.parent
    if not parent.exists():
        raise CombineError(f"Output directory '{parent}' does not exist.")
    if not parent.is_dir():
        raise CombineError(f"Output parent '{parent}' is not a directory.")


def _normalize_format(value: str) -> str:
    if not isinstance(value, str):
        raise CombineError("--format must be a string.")
    normalized = value.strip().lower()
    if normalized.startswith("."):
        normalized = normalized[1:]
    if not normalized:
        raise CombineError("--format must not be empty.")
    return normalized


def _validate_border(border: int) -> int:
    if isinstance(border, bool) or not isinstance(border, int):
        raise CombineError("--border must be a non-negative integer number of pixels.")
    if border < 0:
        raise CombineError("--border must be a non-negative integer number of pixels.")
    return border


def _family_for_suffix(suffix: str, path: Path) -> Literal["pdf", "image"]:
    lowered = suffix.lower()
    if lowered in PDF_SUFFIXES:
        return "pdf"
    if lowered in IMAGE_SUFFIXES:
        return "image"
    supported = ", ".join(sorted(PDF_SUFFIXES | IMAGE_SUFFIXES))
    raise CombineError(f"Unsupported input format '{path.suffix or '(none)'}' for '{path}'. Supported input suffixes: {supported}.")


def _resolve_input(raw: str | Path) -> Path:
    if isinstance(raw, str) and not raw.strip():
        raise CombineError("Input paths must not be empty.")
    path = Path(raw)
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise CombineError(f"Input file '{path}' does not exist.") from exc
    except OSError as exc:
        raise CombineError(f"Cannot access input file '{path}': {exc}") from exc
    if not resolved.is_file():
        raise CombineError(f"Input path '{path}' is not a regular file.")
    return resolved


def plan_combine(inputs: Sequence[str | Path], output: str | Path, *, format: str | None = None, border: int = 0) -> CombinePlan:
    """Validate a combine request without creating or modifying any files.

    At least two explicit input paths are required. Argument order and
    duplicate inputs are preserved. All inputs must belong to one family
    (PDF or raster image), every path must exist as a regular file, the output
    must not exist or alias an input, and output suffix/``format`` must agree.
    PDF plans reject image-only options such as a nonzero border. Image plans
    accept only lossless output formats (:data:`LOSSLESS_IMAGE_FORMATS`).
    """
    input_list = list(inputs)
    if len(input_list) < 2:
        raise CombineError("combine requires at least two explicit input files.")

    border = _validate_border(border)

    resolved_inputs = tuple(_resolve_input(raw) for raw in input_list)
    families = {_family_for_suffix(path.suffix, path) for path in resolved_inputs}
    if len(families) != 1:
        raise CombineError("Cannot combine PDF and image inputs in one command; provide inputs from a single family.")
    family: Literal["pdf", "image"] = next(iter(families))

    if isinstance(output, str) and not output.strip():
        raise CombineError("Output path must not be empty.")
    output_path = Path(output)
    normalized_format = _normalize_format(format) if format is not None else None
    if family == "image" and not output_path.suffix:
        image_format = normalized_format or DEFAULT_IMAGE_FORMAT
        if image_format in LOSSLESS_IMAGE_FORMATS:
            output_path = output_path.with_name(f"{output_path.name}.{image_format}")
    _require_available_output(output_path, resolved_inputs)
    try:
        output_path = output_path.parent.resolve(strict=False) / output_path.name
    except OSError as exc:
        raise CombineError(f"Cannot resolve output path '{output}': {exc}") from exc
    _require_available_output(output_path, resolved_inputs)

    out_suffix = output_path.suffix.lower()

    if family == "pdf":
        if border != 0:
            raise CombineError("--border is only supported when combining images, not PDF files.")
        if out_suffix != ".pdf":
            raise CombineError(f"PDF inputs require a '.pdf' output path; got '{output_path.name}'.")
        if normalized_format is not None and normalized_format != "pdf":
            raise CombineError(f"PDF inputs require format 'pdf'; got '{normalized_format}'.")
        output_format = "pdf"
    else:
        if out_suffix in {".jpg", ".jpeg"} or normalized_format in {"jpg", "jpeg"}:
            raise CombineError("JPEG output is not supported because combine uses lossless output encoding; choose PNG or WebP.")
        if out_suffix not in {".webp", ".png"} or (normalized_format is not None and normalized_format not in LOSSLESS_IMAGE_FORMATS):
            if normalized_format is not None and normalized_format not in LOSSLESS_IMAGE_FORMATS and normalized_format not in {"jpg", "jpeg"}:
                raise CombineError(f"Unsupported output format '{normalized_format}'. Supported lossless image formats: {', '.join(LOSSLESS_IMAGE_FORMATS)}.")
            if out_suffix != ".pdf":
                raise CombineError(f"Unsupported image output suffix '{output_path.suffix or '(none)'}'. Supported lossless image formats: {', '.join(LOSSLESS_IMAGE_FORMATS)}.")
            raise CombineError("Cannot combine image inputs into a PDF output.")
        implied_format = out_suffix[1:]
        if normalized_format is not None and normalized_format != implied_format:
            raise CombineError(f"Output suffix '.{implied_format}' conflicts with requested format '{normalized_format}'.")
        output_format = implied_format

    return CombinePlan(inputs=resolved_inputs, output=output_path, family=family, output_format=output_format, border=border)


def _rect_tuple(rect: Any) -> tuple[float, float, float, float]:
    return (round(float(rect.x0), 6), round(float(rect.y0), 6), round(float(rect.x1), 6), round(float(rect.y1), 6))


def _page_geometry(page: Any) -> tuple[Any, ...]:
    rotation = int(page.rotation)
    if rotation not in (0, 90, 180, 270):
        raise CombineError(f"Unsupported page rotation {rotation}; expected a multiple of 90 degrees.")
    boxes = (page.rect, page.mediabox, page.cropbox, page.trimbox, page.bleedbox, page.artbox)
    rect = page.rect
    media = page.mediabox
    crop = page.cropbox
    for box in boxes:
        values = (float(box.x0), float(box.y0), float(box.x1), float(box.y1))
        if not all(math.isfinite(value) for value in values):
            raise CombineError("PDF page has non-finite geometry.")
    if rect.width <= 0 or rect.height <= 0 or media.width <= 0 or media.height <= 0 or crop.width <= 0 or crop.height <= 0:
        raise CombineError("PDF page has invalid empty geometry.")
    return tuple(_rect_tuple(box) for box in boxes) + (rotation,)


def _metadata_payload(doc: Any) -> tuple[dict[str, str], str]:
    metadata = doc.metadata or {}
    fields = {key: str(metadata.get(key) or "") for key in _METADATA_FIELDS}
    try:
        xmp = str(doc.get_xml_metadata() or "")
    except Exception as exc:
        raise CombineError(f"Could not read PDF XMP metadata: {exc}") from exc
    return fields, xmp


def _metadata_signature(doc: Any) -> tuple[tuple[tuple[str, str], ...], str]:
    fields, xmp = _metadata_payload(doc)
    return tuple(sorted(fields.items())), xmp.strip()


def _validate_pdf_document(doc: Any, source: Path) -> tuple[tuple[Any, ...], ...]:
    if not doc.is_pdf:
        raise CombineError(f"'{source}' is not a PDF document.")
    if doc.needs_pass or doc.is_encrypted:
        raise CombineError(f"'{source}' is encrypted; encrypted PDFs cannot be combined.")
    if doc.is_repaired:
        raise CombineError(f"'{source}' required PDF repair; refusing as a malformed input.")
    if doc.page_count < 1:
        raise CombineError(f"'{source}' contains no pages.")
    if doc.is_form_pdf or doc.get_sigflags() != -1:
        raise CombineError(f"'{source}' contains interactive form fields or signatures; preserving them is unsupported.")
    if doc.embfile_count() > 0:
        raise CombineError(f"'{source}' contains embedded files; preserving them is unsupported.")

    catalog = doc.pdf_catalog()
    for xref in range(1, doc.xref_length()):
        try:
            keys = doc.xref_get_keys(xref)
        except Exception as exc:
            raise CombineError(f"Could not inspect PDF objects in '{source}': {exc}") from exc
        if not keys:
            continue
        try:
            obj = doc.xref_object(xref, compressed=True)
        except Exception as exc:
            raise CombineError(f"Could not inspect PDF objects in '{source}': {exc}") from exc
        match = _FORBIDDEN_PDF_NAME.search(obj)
        if match:
            feature = match.group(1)
            raise CombineError(f"'{source}' contains unsupported or active PDF feature '/{feature}'; refusing to silently discard it.")

    # Inspect the catalog explicitly as well, in case a future PyMuPDF build
    # exposes a compressed object differently through xref iteration.
    try:
        catalog_obj = doc.xref_object(catalog, compressed=True)
    except Exception as exc:
        raise CombineError(f"Could not inspect PDF catalog in '{source}': {exc}") from exc
    match = _FORBIDDEN_PDF_NAME.search(catalog_obj)
    if match:
        raise CombineError(f"'{source}' contains unsupported or active PDF feature '/{match.group(1)}'; refusing to silently discard it.")

    geometries: list[tuple[Any, ...]] = []
    for index in range(doc.page_count):
        try:
            geometries.append(_page_geometry(doc[index]))
        except CombineError as exc:
            raise CombineError(f"'{source}' page {index + 1}: {exc}") from exc
    return tuple(geometries)


def _copy_metadata(target: Any, fields: dict[str, str], xmp: str) -> None:
    try:
        target.set_metadata(fields)
    except Exception as exc:
        raise CombineError(f"Could not preserve PDF metadata: {exc}") from exc
    if xmp.strip():
        try:
            target.set_xml_metadata(xmp)
        except Exception as exc:
            raise CombineError(f"Could not preserve PDF XMP metadata: {exc}") from exc


def _normal_file_mode(parent: Path) -> int:
    with tempfile.TemporaryDirectory(prefix=".combine-mode-", dir=parent) as directory:
        probe = Path(directory) / "probe"
        fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
        try:
            return stat.S_IMODE(os.fstat(fd).st_mode)
        finally:
            os.close(fd)


def _publish_no_clobber(temp_path: Path, output_path: Path) -> None:
    """Publish a complete temp file without replacing an existing path."""
    if os.path.lexists(output_path):
        raise CombineError(f"Output path '{output_path}' already exists; refusing to overwrite it.")
    try:
        if os.name == "posix":
            temp_path.chmod(_normal_file_mode(output_path.parent))
        os.link(temp_path, output_path)
    except FileExistsError as exc:
        raise CombineError(f"Output path '{output_path}' already exists; refusing to overwrite it.") from exc
    except OSError as exc:
        raise CombineError(f"Could not publish '{output_path}' without overwriting or partial output: {exc}") from exc


def combine_pdfs(plan: CombinePlan) -> Path:
    """Combine PDF inputs in plan order into one PDF output.

    All source documents are completely validated before any temporary file
    is created. Pages are inserted with PyMuPDF's page copy, not rendered or
    rebuilt from text. The result is saved with lossless Flate stream
    compression, verified for page count/geometry/metadata, then published
    under the destination name with an atomic no-clobber link. Destination
    aliases, races and failed saves leave existing files untouched and remove
    the temporary file. It returns the published output path.
    """
    if not isinstance(plan, CombinePlan):
        raise CombineError("combine_pdfs requires a CombinePlan.")
    if plan.family != "pdf" or plan.output_format != "pdf":
        raise CombineError("combine_pdfs requires a PDF plan.")
    if plan.border != 0:
        raise CombineError("--border is only supported when combining images, not PDF files.")
    if len(plan.inputs) < 2:
        raise CombineError("combine requires at least two explicit input files.")

    output = Path(plan.output)
    inputs = tuple(Path(path) for path in plan.inputs)
    for source in inputs:
        if not source.exists() or not source.is_file():
            raise CombineError(f"Input file '{source}' is missing or is not a regular file.")
    _require_available_output(output, inputs)

    pymupdf = require("pymupdf", "tmd combine")
    sources: list[Any] = []
    target: Any = None
    temp_path: Path | None = None
    try:
        expected_geometries: list[tuple[Any, ...]] = []
        preserved_fields: dict[str, str] | None = None
        preserved_xmp = ""
        preserved_signature: tuple[tuple[tuple[str, str], ...], str] | None = None

        for source in inputs:
            try:
                doc = pymupdf.open(str(source), filetype="pdf")
            except Exception as exc:
                raise CombineError(f"Could not open PDF '{source}': {exc}") from exc
            sources.append(doc)
            try:
                geometries = _validate_pdf_document(doc, source)
                signature = _metadata_signature(doc)
                fields, xmp = _metadata_payload(doc)
            except CombineError:
                raise
            except Exception as exc:
                raise CombineError(f"Could not validate PDF '{source}': {exc}") from exc

            if preserved_signature is None:
                preserved_signature = signature
                preserved_fields = fields
                preserved_xmp = xmp
            elif signature != preserved_signature:
                raise CombineError(f"'{source}' has document metadata that differs from the first input; combining conflicting PDF metadata is unsupported.")
            expected_geometries.extend(geometries)

        target = pymupdf.open()
        if target is None:
            raise CombineError("Could not allocate a PDF output document.")
        for source, doc in zip(inputs, sources):
            try:
                target.insert_pdf(doc, from_page=0, to_page=doc.page_count - 1, start_at=-1, rotate=-1, links=0, annots=1, widgets=0, final=1)
            except Exception as exc:
                raise CombineError(f"Could not copy pages from '{source}': {exc}") from exc

        if preserved_fields is not None:
            _copy_metadata(target, preserved_fields, preserved_xmp)

        save_kwargs: dict[str, Any] = {"garbage": 3, "clean": 0, "deflate": True, "deflate_images": True, "deflate_fonts": True, "linear": 0, "encryption": pymupdf.PDF_ENCRYPT_NONE, "preserve_metadata": 1, "compression_effort": 100}

        fd, temp_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=str(output.parent))
        os.close(fd)
        temp_path = Path(temp_name)
        try:
            target.save(str(temp_path), **save_kwargs)
        except Exception as exc:
            raise CombineError(f"Could not save combined PDF: {exc}") from exc

        target.close()
        target = None
        for doc in sources:
            doc.close()
        sources.clear()

        try:
            check = pymupdf.open(str(temp_path), filetype="pdf")
        except Exception as exc:
            raise CombineError(f"Could not verify combined PDF: {exc}") from exc
        try:
            if not check.is_pdf or check.is_encrypted or check.needs_pass:
                raise CombineError("Combined PDF verification failed: unexpected encryption or format.")
            if check.page_count != len(expected_geometries):
                raise CombineError(f"Combined PDF verification failed: expected {len(expected_geometries)} pages, found {check.page_count}.")
            for index, expected in enumerate(expected_geometries):
                actual = _page_geometry(check[index])
                if actual != expected:
                    raise CombineError(f"Combined PDF verification failed: page {index + 1} geometry changed.")
            if preserved_signature is not None and _metadata_signature(check) != preserved_signature:
                raise CombineError("Combined PDF verification failed: document metadata was not preserved.")
        finally:
            check.close()

        _publish_no_clobber(temp_path, output)
        temp_path.unlink(missing_ok=True)
        temp_path = None
        return output
    finally:
        if target is not None:
            try:
                target.close()
            except Exception:
                pass
        for doc in sources:
            try:
                doc.close()
            except Exception:
                pass
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _image_pixels_equal(actual: Any, expected: Any) -> bool:
    """Compare decoded pixels in bounded tiles without full-size byte copies."""
    tile_size = 1024
    for top in range(0, expected.height, tile_size):
        for left in range(0, expected.width, tile_size):
            box = (left, top, min(left + tile_size, expected.width), min(top + tile_size, expected.height))
            with actual.crop(box) as actual_tile, expected.crop(box) as expected_tile, actual_tile.convert("RGBA") as rgba_tile:
                if rgba_tile.tobytes() != expected_tile.tobytes():
                    return False
    return True


def _png_high_depth(opened: Any) -> bool:
    position = opened.fp.tell()
    try:
        opened.fp.seek(0)
        header = opened.fp.read(25)
    finally:
        opened.fp.seek(position)
    if len(header) != 25 or header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        raise CombineError("Cannot inspect PNG bit depth: invalid IHDR.")
    return header[24] > 8


def combine_images(plan: CombinePlan) -> Path:
    """Compose decoded first frames at native size and publish losslessly."""
    if not isinstance(plan, CombinePlan) or plan.family != "image" or plan.output_format not in LOSSLESS_IMAGE_FORMATS:
        raise CombineError("combine_images requires an image plan with PNG or WebP output.")
    if not 2 <= len(plan.inputs) <= MAX_IMAGE_INPUTS:
        raise CombineError(f"Image combine requires between 2 and {MAX_IMAGE_INPUTS} inputs.")
    border = _validate_border(plan.border)
    inputs = tuple(Path(path) for path in plan.inputs)
    output = Path(plan.output)
    if output.suffix.lower() != f".{plan.output_format}":
        raise CombineError("Image output suffix does not match the requested format.")
    for source in inputs:
        if not source.is_file() or source.suffix.lower() not in IMAGE_SUFFIXES:
            raise CombineError(f"Image input '{source}' is missing or unsupported.")
    _require_available_output(output, inputs)

    image_module = require("PIL.Image", "tmd combine")
    image_ops = require("PIL.ImageOps", "tmd combine")
    image_module.init()
    encoder = plan.output_format.upper()
    if encoder not in image_module.SAVE:
        raise CombineError(f"{encoder} encoder is unavailable.")

    images: list[Any] = []
    canvas: Any = None
    temp_path: Path | None = None
    try:
        total = 0
        for source in inputs:
            try:
                with image_module.open(source) as opened:
                    if opened.format not in _IMAGE_FORMATS:
                        raise CombineError(f"Unsupported decoded image format in '{source}'.")
                    if (opened.format == "PNG" and _png_high_depth(opened)) or opened.mode in {"I", "F"} or opened.mode.startswith("I;16"):
                        raise CombineError(f"Image '{source}' has a high-depth pixel mode that cannot be preserved in RGBA output.")
                    width, height = opened.size
                    pixels = width * height
                    if width <= 0 or height <= 0 or pixels > MAX_IMAGE_PIXELS:
                        raise CombineError(f"Image '{source}' exceeds the per-image pixel limit or has invalid dimensions.")
                    total += pixels
                    if total > MAX_TOTAL_IMAGE_PIXELS:
                        raise CombineError("Images exceed the aggregate pixel limit.")
                    opened.seek(0)
                    normalized = image_ops.exif_transpose(opened)
                    try:
                        images.append(normalized.convert("RGBA"))
                    finally:
                        if normalized is not opened:
                            normalized.close()
            except CombineError:
                raise
            except Exception as exc:
                raise CombineError(f"Could not decode image '{source}': {exc}") from exc

        width = sum(image.width for image in images) + border * (len(images) - 1)
        height = max(image.height for image in images)
        if width * height > MAX_CANVAS_PIXELS:
            raise CombineError("Combined image exceeds the canvas pixel limit.")
        if encoder == "WEBP" and (width > MAX_WEBP_DIMENSION or height > MAX_WEBP_DIMENSION):
            raise CombineError("Combined image exceeds the WebP dimension limit.")
        canvas = image_module.new("RGBA", (width, height), (0, 0, 0, 0))
        x = 0
        for index, image in enumerate(images):
            if index and border:
                canvas.paste((0, 0, 0, 255), (x, 0, x + border, height))
                x += border
            canvas.paste(image, (x, 0))
            x += image.width

        fd, temp_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=str(output.parent))
        temp_path = Path(temp_name)
        os.close(fd)
        try:
            options = {"lossless": True, "exact": True} if encoder == "WEBP" else {}
            canvas.save(temp_path, format=encoder, **options)
            with image_module.open(temp_path) as check:
                if check.format != encoder or check.size != canvas.size or not _image_pixels_equal(check, canvas):
                    raise CombineError("Combined image verification failed: encoded pixels changed.")
        except CombineError:
            raise
        except Exception as exc:
            raise CombineError(f"Could not encode or verify combined image: {exc}") from exc
        _publish_no_clobber(temp_path, output)
        temp_path.unlink(missing_ok=True)
        temp_path = None
        return output
    finally:
        for image in images:
            image.close()
        if canvas is not None:
            canvas.close()
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def combine(plan: CombinePlan) -> Path:
    """Dispatch a validated combine plan."""
    if not isinstance(plan, CombinePlan):
        raise CombineError("combine requires a CombinePlan.")
    if plan.family == "pdf":
        return combine_pdfs(plan)
    if plan.family == "image":
        return combine_images(plan)
    raise CombineError("Unsupported combine family.")
