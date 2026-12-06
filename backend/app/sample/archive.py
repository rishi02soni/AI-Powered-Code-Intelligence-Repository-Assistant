from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def sample_zip() -> bytes:
    source = Path(__file__).parent / "meridian-commerce"
    buffer = BytesIO()
    with ZipFile(buffer, mode="w", compression=ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            relative = path.relative_to(source)
            if path.is_file() and not any(part.startswith((".", "__pycache__")) for part in relative.parts):
                entry = ZipInfo(relative.as_posix())
                archive.writestr(entry, path.read_bytes(), compress_type=ZIP_DEFLATED)
    return buffer.getvalue()
