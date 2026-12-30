"""No user images, third-party downloads, local file names or model calls."""
import asyncio
from hashlib import sha256
from io import BytesIO
import struct
from types import SimpleNamespace
import zlib

from PIL import Image, PngImagePlugin
import pytest
from starlette.datastructures import Headers

from backend.snow_app import chat_images as images


def picture(fmt="PNG", *, color="red", mode="RGB", size=(32, 16), **options):
    buf = BytesIO()
    Image.new(mode, size, color).save(buf, fmt, **options)
    return buf.getvalue()


@pytest.mark.parametrize("fmt", ("JPEG", "PNG", "WEBP"))
def test_static_raster_oriented_and_discarded_metadata(fmt):
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "SYNTHETIC-METADATA"
    info = PngImagePlugin.PngInfo()
    info.add_text("description", "SYNTHETIC-METADATA")
    raw = picture(fmt, size=(2560, 1280), exif=exif, pnginfo=info)
    assert b"SYNTHETIC-METADATA" in raw
    cleaned = images.normalize(raw)
    assert cleaned.original_digest == sha256(raw).hexdigest()
    assert b"SYNTHETIC-METADATA" not in cleaned.jpeg
    assert cleaned.jpeg != raw
    assert cleaned.original_digest not in repr(cleaned)
    with Image.open(BytesIO(cleaned.jpeg)) as result:
        assert result.format == "JPEG"
        assert result.size == (960, 1920)
        assert not result.getexif()
        assert not {"icc_profile", "xmp", "comment"} & set(result.info)
    for invalid in (raw + raw, raw + b"garbage", raw[:-3]):
        with pytest.raises(images.ImageError):
            images.normalize(invalid)


@pytest.mark.parametrize("fmt", ("PNG", "WEBP"))
def test_alpha_does_not_reveal_hidden_content_and_animations_are_rejected(fmt):
    raw = picture(fmt, mode="RGBA", color=(255, 0, 0, 0))
    result = images.normalize(raw)
    with Image.open(BytesIO(result.jpeg)) as decoded:
        assert decoded.getpixel((5, 5)) == (255, 255, 255)
    animation = picture(fmt, save_all=True, append_images=[Image.new("RGB", (32, 16), "blue")], duration=20)
    with pytest.raises(images.ImageError):
        images.normalize(animation)


def test_high_entropy_jpeg_and_progressive_scan_are_bounded():
    noisy = Image.effect_noise((1920, 1920), 105)
    data = BytesIO()
    noisy.save(data, "JPEG", quality=95, progressive=True)
    assert len(data.getvalue()) > images.MAX_ENCODED
    normalized = images.normalize(data.getvalue())
    assert len(normalized.jpeg) <= images.MAX_ENCODED
    width, height = Image.open(BytesIO(normalized.jpeg)).size
    assert 896 <= width == height <= 1920


@pytest.mark.parametrize("raw", [b"", b"RIFF", b"\xff\xd8\xff", b"<svg/>", b"https://fixture.invalid/pic",
                                  b"data:image/jpeg;base64,xx", picture("GIF"), picture("BMP"), picture("TIFF")])
def test_neither_file_label_proxy_url_nor_alternate_pillow_formats_are_accepted(raw):
    with pytest.raises(images.ImageError, match="image_invalid"):
        images.normalize(raw)


def test_bound_dimensions_before_decode_and_reject_crc_errors(monkeypatch):
    raw = bytearray(picture())
    raw[-1] ^= 1
    with pytest.raises(images.ImageError):
        images.normalize(bytes(raw))

    def forbidden(*_args, **_kwargs):
        pytest.fail("allocation before the header check")

    valid = picture()
    monkeypatch.setattr(Image, "open", forbidden)
    for width, height in ((8193, 1), (5000, 4801), (8192, 8192)):
        raw = bytearray(valid)
        struct.pack_into(">II", raw, 16, width, height)
        struct.pack_into(">I", raw, 29, zlib.crc32(raw[12:29]))
        with pytest.raises(images.ImageError, match="image_too_large"):
            images.normalize(bytes(raw))
    stream = b"WEBPVP8X" + struct.pack("<I", 10) + bytes(4) + b"\xff" * 6
    with pytest.raises(images.ImageError, match="image_too_large"):
        images.normalize(b"RIFF" + struct.pack("<I", len(stream)) + stream)
    with pytest.raises(images.ImageError, match="image_too_large"):
        images.normalize(b"x" * (images.MAX_ORIGINAL + 1))


def test_chunked_frame_has_independent_limits_and_refuses_ambiguous_headers():
    async def run():
        headers = {"Content-Type": "application/octet-stream", "X-Snow-Chat-Route": "v2",
                   "X-Snow-Envelope-Bytes": "2", "X-Snow-Image-Consent": "1"}
        async def receive(*chunks, **kwargs):
            async def stream():
                for chunk in chunks:
                    yield chunk
            request = SimpleNamespace(stream=stream, state=SimpleNamespace(), headers=Headers({**headers, **kwargs}))
            await images.receive(request, limit=65536, group_limit=2**21, timeout=5, slots=slots)
            return request
        slots = asyncio.Semaphore(1)
        pic = picture()
        request = await receive(b"{", b"}" + pic[:10], pic[10:])
        assert request._body == b"{}" and request.state.image_route == "v2"
        assert request.state.chat_image.original_digest == sha256(pic).hexdigest()
        for changes in ({"X-Snow-Chat-Route": "circle"}, {"X-Snow-Envelope-Bytes": "65537"},
                        {"X-Snow-Image-Consent": "true"}, {"X-Snow-Recovery-Only": "1"},
                        {"Content-Type": "application/json"}, {"Content-Encoding": "gzip"}):
            with pytest.raises(images.ImageError):
                await receive(b"{}" + pic, **changes)
        with pytest.raises(images.ImageError, match="image_too_large"):
            await receive(b"{}", b"x" * images.MAX_ORIGINAL, b"x")
        assert not slots.locked()
        async with slots:
            with pytest.raises(images.ImageError, match="image_busy"):
                await receive(b"{}" + pic)
        duplicated = Headers(headers).mutablecopy()
        duplicated.append("X-Snow-Chat-Route", "v2")
        with pytest.raises(images.ImageError):
            images.frame(duplicated, 65536, 2**21)

    asyncio.run(run())
