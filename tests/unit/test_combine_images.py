"""Synthetic image-combine tests; no real documents are used."""

import os
import stat
import struct
import zlib
from pathlib import Path

import pytest
from PIL import Image, ImageOps

import src.combine as combining


def image(path: Path, size=(2, 2), color=(1, 2, 3, 255), **options) -> Path:
    Image.new("RGBA", size, color).save(path, **options)
    return path


@pytest.mark.parametrize("extension", ["png", "webp"])
def test_real_encoders_preserve_pixels_and_padding(tmp_path, extension):
    first = image(tmp_path / "first.png", (2, 1), (20, 40, 60, 0))
    second = image(tmp_path / "second.png", (1, 2), (120, 50, 80, 123))
    output = tmp_path / f"out.{extension}"
    combining.combine(combining.plan_combine([first, second], output, border=1))
    with Image.open(output) as result:
        rgba = result.convert("RGBA")
        assert rgba.size == (4, 2)
        assert rgba.getpixel((0, 0)) == (20, 40, 60, 0)
        assert rgba.getpixel((0, 1)) == (0, 0, 0, 0)
        assert rgba.getpixel((2, 1)) == (0, 0, 0, 255)
        assert rgba.getpixel((3, 1)) == (120, 50, 80, 123)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions required")
@pytest.mark.parametrize("extension", ["png", "webp"])
def test_output_permissions_match_normal_creation(tmp_path, monkeypatch, extension):
    first = image(tmp_path / "first.png")
    second = image(tmp_path / "second.png")
    reference = tmp_path / "reference"
    fd = os.open(reference, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
    os.close(fd)
    expected = stat.S_IMODE(reference.stat().st_mode)
    original_save = Image.Image.save

    def check_private(image_instance, destination, *args, **kwargs):
        assert stat.S_IMODE(Path(destination).stat().st_mode) & 0o077 == 0
        return original_save(image_instance, destination, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", check_private)
    output = tmp_path / f"out.{extension}"
    combining.combine(combining.plan_combine([first, second], output))
    assert stat.S_IMODE(output.stat().st_mode) == expected


def test_gif_first_frame_exif_and_duplicate_order(tmp_path):
    gif = tmp_path / "animated.gif"
    Image.new("RGB", (1, 1), "red").save(gif, save_all=True, append_images=[Image.new("RGB", (1, 1), "blue")])
    oriented = tmp_path / "oriented.png"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (2, 1), "green").save(oriented, exif=exif)
    output = tmp_path / "out.png"
    combining.combine(combining.plan_combine([gif, oriented, gif], output))
    with Image.open(output) as result:
        assert result.size == (3, 2)
        assert result.getpixel((0, 0)) == (255, 0, 0, 255)
        assert result.getpixel((1, 1)) == (0, 128, 0, 255)
        assert result.getpixel((2, 0)) == (255, 0, 0, 255)


@pytest.mark.parametrize("limit,value,match", [("MAX_IMAGE_INPUTS", 1, "between"), ("MAX_IMAGE_PIXELS", 3, "per-image"), ("MAX_TOTAL_IMAGE_PIXELS", 7, "aggregate"), ("MAX_CANVAS_PIXELS", 7, "canvas"), ("MAX_WEBP_DIMENSION", 3, "WebP dimension")])
def test_limits_before_canvas_allocation(tmp_path, monkeypatch, limit, value, match):
    first = image(tmp_path / "first.png")
    second = image(tmp_path / "second.png")
    output = tmp_path / "out.webp"
    plan = combining.plan_combine([first, second], output)
    monkeypatch.setattr(combining, limit, value)
    monkeypatch.setattr(Image, "new", lambda *args, **kwargs: pytest.fail("canvas allocated"))
    with pytest.raises(combining.CombineError, match=match):
        combining.combine_images(plan)
    assert not output.exists()


def test_corrupt_and_unsupported_decoded_format_leave_no_output(tmp_path):
    first = image(tmp_path / "first.png")
    invalid = tmp_path / "invalid.png"
    invalid.write_bytes(b"not an image")
    output = tmp_path / "out.png"
    with pytest.raises(combining.CombineError, match="decode"):
        combining.combine_images(combining.plan_combine([first, invalid], output))
    assert not output.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["first.png", "invalid.png"]
    invalid.write_bytes(b"P6\n1 1\n255\n\x00\x00\x00")
    with pytest.raises(combining.CombineError, match="Unsupported decoded"):
        combining.combine_images(combining.plan_combine([first, invalid], output))
    assert not output.exists()


def test_high_depth_rejected_without_silent_precision_loss(tmp_path):
    first = image(tmp_path / "first.png")
    high_depth = tmp_path / "high.png"
    Image.new("I;16", (1, 1), 1000).save(high_depth)
    output = tmp_path / "out.png"
    with pytest.raises(combining.CombineError, match="high-depth"):
        combining.combine_images(combining.plan_combine([first, high_depth], output))
    assert not output.exists()


@pytest.mark.parametrize("color_type,samples", [(2, (0x1234, 0x5678, 0x9ABC)), (6, (0x1234, 0x5678, 0x9ABC, 0xDEF0))])
def test_multichannel_16_bit_png_rejected(tmp_path, color_type, samples):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    first = image(tmp_path / "first.png")
    high_depth = tmp_path / "high.png"
    header = struct.pack(">IIBBBBB", 1, 1, 16, color_type, 0, 0, 0)
    pixels = b"\x00" + struct.pack(f">{len(samples)}H", *samples)
    high_depth.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))
    with Image.open(high_depth) as opened:
        assert opened.mode in {"RGB", "RGBA"}
    output = tmp_path / "out.png"
    with pytest.raises(combining.CombineError, match="high-depth"):
        combining.combine_images(combining.plan_combine([first, high_depth], output))
    assert sorted(path.name for path in tmp_path.iterdir()) == ["first.png", "high.png"]


def test_encoder_failure_cleans_temp(tmp_path, monkeypatch):
    first = image(tmp_path / "first.png")
    second = image(tmp_path / "second.png")
    output = tmp_path / "out.png"
    plan = combining.plan_combine([first, second], output)

    def fail_save(*args, **kwargs):
        raise OSError("synthetic encoder failure")

    monkeypatch.setattr(Image.Image, "save", fail_save)
    with pytest.raises(combining.CombineError, match="encode"):
        combining.combine_images(plan)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["first.png", "second.png"]


def test_publication_collision_keeps_existing_file_and_cleans_temp(tmp_path, monkeypatch):
    first = image(tmp_path / "first.png")
    second = image(tmp_path / "second.png")
    output = tmp_path / "out.png"
    plan = combining.plan_combine([first, second], output)
    original = combining.os.link

    def collide(temp, destination):
        Path(destination).write_bytes(b"existing")
        original(temp, destination)

    monkeypatch.setattr(combining.os, "link", collide)
    with pytest.raises(combining.CombineError, match="already exists"):
        combining.combine_images(plan)
    assert output.read_bytes() == b"existing"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["first.png", "out.png", "second.png"]


@pytest.mark.parametrize("extension", ["png", "webp"])
def test_mixed_formats_full_decoded_pixel_parity(tmp_path, extension):
    inputs = []
    formats = [("png", "PNG"), ("jpg", "JPEG"), ("bmp", "BMP"), ("tiff", "TIFF"), ("gif", "GIF"), ("webp", "WEBP")]
    for index, (suffix, image_format) in enumerate(formats):
        path = tmp_path / f"input-{index}.{suffix}"
        source = Image.new("RGB", (index + 2, index % 3 + 2))
        for y in range(source.height):
            for x in range(source.width):
                source.putpixel((x, y), ((x * 37 + index * 11) % 256, (y * 43 + index * 23) % 256, (x * 19 + y * 17) % 256))
        options = {"lossless": True} if image_format == "WEBP" else {}
        if image_format == "GIF":
            options = {"save_all": True, "append_images": [Image.new("RGB", source.size, "white")]}
        source.save(path, format=image_format, **options)
        inputs.append(path)

    normalized = []
    for path in inputs:
        with Image.open(path) as source:
            source.seek(0)
            normalized.append(ImageOps.exif_transpose(source).convert("RGBA"))
    width = sum(im.width for im in normalized) + len(normalized) - 1
    height = max(im.height for im in normalized)
    expected = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    x = 0
    for index, im in enumerate(normalized):
        if index:
            expected.paste((0, 0, 0, 255), (x, 0, x + 1, height))
            x += 1
        expected.paste(im, (x, 0))
        x += im.width
    output = tmp_path / f"out.{extension}"
    combining.combine(combining.plan_combine(inputs, output, border=1))
    with Image.open(output) as result:
        assert result.size == expected.size
        assert result.convert("RGBA").tobytes() == expected.tobytes()


def test_dangling_destination_symlink_is_not_followed(tmp_path):
    first = image(tmp_path / "first.png")
    second = image(tmp_path / "second.png")
    target = tmp_path / "missing.png"
    output = tmp_path / "out.png"
    try:
        output.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"Creating symlinks is unavailable: {exc}")
    with pytest.raises(combining.CombineError, match="already exists"):
        combining.plan_combine([first, second], output)
    assert output.is_symlink()
    assert not target.exists()


def test_destination_parent_resolved_but_leaf_preserved(tmp_path):
    first = image(tmp_path / "first.png")
    second = image(tmp_path / "second.png")
    directory = tmp_path / "real"
    directory.mkdir()
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(directory, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Creating directory symlinks is unavailable: {exc}")
    output = alias / "out.png"
    plan = combining.plan_combine([first, second], output)
    assert plan.output == directory.resolve() / "out.png"
    target = tmp_path / "missing.png"
    try:
        output.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"Creating file symlinks is unavailable: {exc}")
    with pytest.raises(combining.CombineError, match="already exists"):
        combining.combine_images(plan)
    assert output.is_symlink()
    assert not target.exists()


def test_unavailable_encoder_fails_without_writing(tmp_path, monkeypatch):
    first = image(tmp_path / "first.png")
    second = image(tmp_path / "second.png")
    output = tmp_path / "out.png"
    plan = combining.plan_combine([first, second], output)
    Image.init()
    monkeypatch.delitem(Image.SAVE, "PNG")
    with pytest.raises(combining.CombineError, match="encoder is unavailable"):
        combining.combine_images(plan)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["first.png", "second.png"]


def test_late_decode_failure_leaves_sources_and_no_output(tmp_path):
    first = image(tmp_path / "first.png")
    second = image(tmp_path / "second.png")
    broken = image(tmp_path / "broken.png", (8, 8))
    broken.write_bytes(broken.read_bytes()[:41])
    with Image.open(broken) as opened:
        assert opened.size == (8, 8)
    originals = {path: path.read_bytes() for path in (first, second, broken)}
    output = tmp_path / "out.png"
    with pytest.raises(combining.CombineError, match="decode"):
        combining.combine_images(combining.plan_combine([first, second, broken], output))
    assert all(path.read_bytes() == data for path, data in originals.items())
    assert sorted(p.name for p in tmp_path.iterdir()) == ["broken.png", "first.png", "second.png"]


def test_pixel_comparison_checks_later_tiles():
    expected = Image.new("RGBA", (1025, 1025), (1, 2, 3, 255))
    actual = expected.copy()
    assert combining._image_pixels_equal(actual, expected)
    actual.putpixel((1024, 1024), (3, 2, 1, 255))
    assert not combining._image_pixels_equal(actual, expected)
