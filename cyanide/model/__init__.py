"""Pure-Python data model (no GTK, no PyMuPDF) — unit-testable headless."""

from .annotations import (Annotation, ImageAnnot, InkAnnot, MarkupAnnot, ShapeAnnot,  # noqa: F401
                          TextAnnot, new_id)
from .commands import (AddAnnots, Batch, Command, History, InsertPage, RemoveAnnots,  # noqa: F401
                       RemovePage, SetDocAttr, UpdateAnnots, command_from_dict)
from .document import Document, DocumentError, Page  # noqa: F401
from .geometry import Point, Rect  # noqa: F401
from .schema import SCHEMA_VERSION, SchemaError  # noqa: F401
