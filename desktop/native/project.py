"""Read and write the portable Drawing Studio manifest and original model bytes."""
import copy
import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QIODevice, QSaveFile

MAGIC = b"FIXBOI1\n"
HEADER = struct.Struct("<8sI")
MANIFEST_LIMIT = 16 * 1024 * 1024
MODEL_EXTENSIONS = {".3dm", ".obj", ".ifc", ".gltf", ".glb"}


@dataclass
class Project:
    manifest: dict
    model_bytes: bytes = b""

    @property
    def name(self):
        return Path(self.manifest["source"].get("name", "The Optics Building")).stem

    @property
    def working(self):
        return self.manifest["drawings"]["working"]

    @property
    def settings(self):
        return self.working["settings"]

    @property
    def views(self):
        return self.manifest["drawings"]["views"]

    @classmethod
    def new(cls, name, data, modified=0, *, sample=False):
        return cls({
            "id": uuid4().hex, "mode": "nav", "units": "auto",
            "source": {"type": "optics-sample"} if sample else {
                "type": "file", "name": name, "size": len(data), "lastModified": modified
            },
            "drawings": {
                "working": {"settings": {"planes": [], "view": "axo", "volumeMode": "outside"},
                            "titles": [Path(name).stem, "", ""]},
                "views": [], "papers": []
            }
        }, data)

    def replace_model(self, path, data):
        return Project({
            **copy.deepcopy(self.manifest),
            "source": {"type": "file", "name": path.name, "size": len(data),
                       "lastModified": path.stat().st_mtime_ns // 1_000_000}
        }, data)

    @classmethod
    def read(cls, path):
        with path.open("rb") as file:
            header = file.read(HEADER.size)
            if len(header) != HEADER.size:
                raise ValueError("This file is not a supported Drawing Studio project.")
            magic, length = HEADER.unpack(header)
            if magic != MAGIC or not 0 < length <= MANIFEST_LIMIT:
                raise ValueError("This file is not a supported Drawing Studio project.")
            manifest = json.loads(file.read(length))
            if not isinstance(manifest, dict):
                raise ValueError("This project has an invalid manifest.")
            drawings = manifest.get("drawings")
            working = drawings.get("working") if isinstance(drawings, dict) else None
            settings = working.get("settings") if isinstance(working, dict) else None
            if (
                not re.fullmatch(r"[0-9a-f]{32}", str(manifest.get("id", "")))
                or not isinstance(drawings, dict) or not isinstance(drawings.get("views"), list)
                or not isinstance(settings, dict) or not isinstance(settings.get("planes"), list)
            ):
                raise ValueError("The project is missing its working sheet or saved views.")
            source = manifest.get("source")
            size = path.stat().st_size - HEADER.size - length
            if isinstance(source, dict) and source.get("type") == "optics-sample" and size == 0:
                return cls(manifest)
            if (
                not isinstance(source, dict) or source.get("type") != "file"
                or not isinstance(source.get("name"), str)
                or Path(source["name"]).suffix.lower() not in MODEL_EXTENSIONS
                or source.get("size") != size or size <= 0
            ):
                raise ValueError("The project's source model is missing or incomplete.")
            data = file.read()
            if len(data) != size:
                raise ValueError("The project's source model changed while it was opening.")
        return cls(manifest, data)

    def save(self, path):
        manifest = json.dumps(self.manifest, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        if not 0 < len(manifest) <= MANIFEST_LIMIT:
            raise ValueError("The project settings are too large to save.")
        file = QSaveFile(str(path))
        if not file.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(file.errorString())
        for data in (HEADER.pack(MAGIC, len(manifest)), manifest, self.model_bytes):
            if file.write(data) != len(data):
                file.cancelWriting()
                raise OSError(file.errorString())
        if not file.commit():
            raise OSError(file.errorString())
