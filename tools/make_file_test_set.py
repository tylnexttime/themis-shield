"""Write a small, deterministic test set of real-looking Office and OpenDocument files (DEV-DEBT DD-45; release
checklist item 6).

    python tools/make_file_test_set.py --out DIR      writes 24 files and manifest.json (DIR must be empty or new)

Twelve files are CLEAN (no personal data at all: equipment lists, timetables, budgets; authors are roles, never
people) and twelve carry INVENTED personal data, placed where a person would put it and in a few less obvious parts
(a comment author, a hidden sheet, speaker notes, a pivot cache, a chart cache, SharePoint metadata). Every name,
number and address here is made up; phone numbers are from the ranges ACMA sets aside for fiction (0491 570 xxx,
03 5550 xxxx).

How the files are made (decided 11/12/2026, recorded in docs/FORMATS.md): with the standard library only (zipfile and
hand-written XML), not with python-docx, openpyxl, python-pptx or odfpy. None of the four is installed in the project
venv and the brief allowed no install; a library-built set would also make the pinned friction figure depend on the
library versions a machine happens to have. Instead each file carries the part inventory that Microsoft Office or
LibreOffice writes for the features it uses (themes, settings, chart style parts, printer settings, a chart's
embedded workbook, LibreOffice's layout cache and Configurations2 folders, thumbnails), as described in ECMA-376 and
ODF 1.3 and as those programs are known to write them. They are NOT files saved by Office or LibreOffice: see
``OFFICE_LIKE`` on each file for the parts modelled on those programs rather than on the minimum a library writes.

Deterministic: fixed seed, fixed zip timestamps and member order; the same run gives the same bytes.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import random
import re
import struct
import sys
import zipfile
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

SEED = 20261211
ZIP_DATE = (2026, 11, 30, 9, 0, 0)
ORG = "Murray Plains Technical College"         # invented
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
LIBRARIES = {"python-docx": "docx", "openpyxl": "openpyxl", "python-pptx": "pptx", "odfpy": "odf"}


@dataclass
class Planted:
    value: str
    where: str


@dataclass
class TestFile:
    name: str
    kind: str
    clean: bool
    title: str
    features: list[str]
    office_like: list[str] = field(default_factory=list)   # parts modelled on Office/LibreOffice, not on a library
    planted: list[Planted] = field(default_factory=list)
    data: bytes = b""


def library_status() -> dict[str, str]:
    """Which of the four libraries the brief names are importable here (reported; none is used)."""
    import importlib.util
    return {name: ("installed" if importlib.util.find_spec(module) else "not installed")
            for name, module in LIBRARIES.items()}


def x(value) -> str:
    return escape(str(value), {'"': "&quot;"})


# ---------------------------------------------------------------------------------------------------- binary pieces
def png(width: int = 8, height: int = 8, rgb=(30, 90, 150)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


# An 8 x 6 grey JPEG (made once with Pillow and checked to decode; kept as bytes so the generator needs no library).
JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300100b0c0e0c0a100e0d0e1211101318281a181616183123251d283a333d"
    "3c3933383740485c4e404457453738506d51575f626768673e4d71797064785c656763ffdb0043011112121815182f1a1a2f6342384263"
    "63636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363ffc0001108"
    "0006000803012200021101031101ffc4001f0000010501010101010100000000000000000102030405060708090a0bffc400b5100002"
    "010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a16"
    "1718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a8384858687"
    "88898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6"
    "e7e8e9eaf1f2f3f4f5f6f7f8f9faffc4001f0100030101010101010101010000000000000102030405060708090a0bffc400b5110002"
    "0102040403040705040400010277000102031104052131061241510761711322328108144291a1b1c109233352f0156272d10a162434"
    "e125f11718191a262728292a35363738393a434445464748494a535455565758595a636465666768696a737475767778797a82838485"
    "868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5"
    "e6e7e8e9eaf2f3f4f5f6f7f8f9faffda000c03010002110311003f00e9a8a28a623fffd9")


def wmf() -> bytes:
    """A placeable Windows Metafile with only a header and the end record (the shape of an Office 'preview picture')."""
    words = struct.unpack("<10H", struct.pack("<IHhhhhHI", 0x9AC6CDD7, 0, 0, 0, 1000, 750, 1440, 0))
    checksum = 0
    for word in words:
        checksum ^= word
    placeable = struct.pack("<IHhhhhHIH", 0x9AC6CDD7, 0, 0, 0, 1000, 750, 1440, 0, checksum)
    header = struct.pack("<HHHIHIH", 1, 9, 0x0300, 9 + 3, 0, 3, 0)
    return placeable + header + struct.pack("<IH", 3, 0)


def devmode(device: str = "Level 2 Copier") -> bytes:
    """A Windows DEVMODE, as Office keeps in printerSettings1.bin when a sheet or deck has been set up to print."""
    name = device.encode("utf-16-le")[:62].ljust(64, b"\x00")
    fixed = struct.pack("<HHHHI", 0x0401, 0x0001, 220, 0, 0x0001FF1F)
    fields = struct.pack("<hhhhhhhhhhhh", 2, 9, 0, 0, 100, 1, 7, 600, 1, 600, 1, 0)
    return (name + fixed + fields).ljust(220, b"\x00")


def layout_cache() -> bytes:
    """LibreOffice Writer's layout cache (a small binary record of page breaks it writes beside content.xml)."""
    return struct.pack("<HHI", 1, 2, 3) + bytes(range(16)) + struct.pack("<IIII", 1, 0, 42, 7)


def svm_replacement() -> bytes:
    """The replacement graphic LibreOffice stores for an embedded object (a StarView metafile header)."""
    return b"VCLMTF" + struct.pack("<HIIII", 1, 49, 0, 1, 0) + bytes(32)


def package(parts: list[tuple[str, str | bytes]], mimetype: bytes | None = None) -> bytes:
    """One zip, deterministic: fixed timestamps, permissions and member order; ODF's mimetype stored first."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        if mimetype is not None:
            info = zipfile.ZipInfo("mimetype", ZIP_DATE)
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, mimetype)
        for name, data in parts:
            info = zipfile.ZipInfo(name, ZIP_DATE)
            folder = name.endswith("/")
            info.compress_type = zipfile.ZIP_STORED if folder else zipfile.ZIP_DEFLATED
            info.external_attr = (0o40755 << 16 | 0x10) if folder else (0o644 << 16)
            archive.writestr(info, data if isinstance(data, bytes) else data.encode("utf-8"))
    return buffer.getvalue()


# ----------------------------------------------------------------------------------------------- Office Open XML
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
OO = "application/vnd.openxmlformats-officedocument."
REL_TYPES = {
    "core": "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
    "thumbnail": "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail",
    "app": RT + "extended-properties", "custom": RT + "custom-properties",
    "commentsExtended": "http://schemas.microsoft.com/office/2011/relationships/commentsExtended",
    "commentsIds": "http://schemas.microsoft.com/office/2016/09/relationships/commentsIds",
    "people": "http://schemas.microsoft.com/office/2011/relationships/people",
    "chartStyle": "http://schemas.microsoft.com/office/2011/relationships/chartStyle",
    "chartColorStyle": "http://schemas.microsoft.com/office/2011/relationships/chartColorStyle",
}
A_NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
R_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
C_URI = "http://schemas.openxmlformats.org/drawingml/2006/chart"


def rels(*items) -> str:
    out = [HEAD, f'<Relationships xmlns="{PKG_REL}">']
    for rid, kind, target, *external in items:
        mode = ' TargetMode="External"' if external and external[0] else ""
        out.append(f'<Relationship Id="{rid}" Type="{REL_TYPES.get(kind, RT + kind)}" Target="{x(target)}"{mode}/>')
    out.append("</Relationships>")
    return "".join(out)


def _override(name: str) -> str | None:
    stem = name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    base = re.sub(r"\d+$", "", stem)
    if name == "docProps/core.xml":
        return "application/vnd.openxmlformats-package.core-properties+xml"
    if name == "docProps/app.xml":
        return OO + "extended-properties+xml"
    if name == "docProps/custom.xml":
        return OO + "custom-properties+xml"
    if name.startswith("customXml/"):
        return OO + "customXmlProperties+xml" if base == "itemProps" else None
    if "/theme/" in name:
        return OO + "theme+xml"
    if "/charts/" in name:
        return {"chart": OO + "drawingml.chart+xml", "style": "application/vnd.ms-office.chartstyle+xml",
                "colors": "application/vnd.ms-office.chartcolorstyle+xml"}[base]
    if name.startswith("word/"):
        return OO + ("wordprocessingml.document.main+xml" if base == "document" else f"wordprocessingml.{base}+xml")
    if name.startswith("xl/"):
        return OO + {"workbook": "spreadsheetml.sheet.main+xml", "sheet": "spreadsheetml.worksheet+xml",
                     "drawing": "drawing+xml"}.get(base, f"spreadsheetml.{base}+xml")
    if name.startswith("ppt/"):
        return OO + ("presentationml.presentation.main+xml" if base == "presentation" else
                     "presentationml.comments+xml" if base == "comment" else f"presentationml.{base}+xml")
    return None


def content_types(names: list[str], printer: str = "spreadsheetml") -> str:
    defaults = {"rels": "application/vnd.openxmlformats-package.relationships+xml", "xml": "application/xml",
                "png": "image/png", "jpeg": "image/jpeg", "wmf": "image/x-wmf", "vml": OO + "vmlDrawing",
                "xlsx": OO + "spreadsheetml.sheet", "bin": OO + f"{printer}.printerSettings"}
    used = {name.rsplit(".", 1)[-1] for name in names}
    out = [HEAD, '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">']
    out += [f'<Default Extension="{ext}" ContentType="{ct}"/>' for ext, ct in defaults.items()
            if ext in used or ext in ("rels", "xml")]
    for name in names:
        if name.endswith(".xml") and (ct := _override(name)):
            out.append(f'<Override PartName="/{name}" ContentType="{ct}"/>')
    out.append("</Types>")
    return "".join(out)


def ooxml(parts: list[tuple[str, str | bytes]], printer: str = "spreadsheetml") -> bytes:
    names = [name for name, _ in parts]
    return package([("[Content_Types].xml", content_types(names, printer))] + parts)


def core_xml(title: str, creator: str, last_by: str, created: str, modified: str, subject: str = "",
             keywords: str = "", description: str = "", revision: int = 4) -> str:
    ns = ('xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
          'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
          'xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"')
    body = f"<dc:title>{x(title)}</dc:title>"
    body += f"<dc:subject>{x(subject)}</dc:subject>" if subject else ""
    body += f"<dc:creator>{x(creator)}</dc:creator>"
    body += f"<cp:keywords>{x(keywords)}</cp:keywords>" if keywords else ""
    body += f"<dc:description>{x(description)}</dc:description>" if description else ""
    body += (f"<cp:lastModifiedBy>{x(last_by)}</cp:lastModifiedBy><cp:revision>{revision}</cp:revision>"
             f'<dcterms:created xsi:type="dcterms:W3CDTF">{created}</dcterms:created>'
             f'<dcterms:modified xsi:type="dcterms:W3CDTF">{modified}</dcterms:modified>')
    return HEAD + f"<cp:coreProperties {ns}>{body}</cp:coreProperties>"


def app_xml(application: str, extra: str = "", company: str = ORG) -> str:
    return HEAD + ('<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
                   'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
                   f"<TotalTime>38</TotalTime>{extra}<Application>{application}</Application><DocSecurity>0</DocSecurity>"
                   f"<ScaleCrop>false</ScaleCrop><Company>{x(company)}</Company><LinksUpToDate>false</LinksUpToDate>"
                   "<SharedDoc>false</SharedDoc><HyperlinksChanged>false</HyperlinksChanged>"
                   "<AppVersion>16.0000</AppVersion></Properties>")


def titles_of_parts(label: str, names: list[str]) -> str:
    items = "".join(f"<vt:lpstr>{x(n)}</vt:lpstr>" for n in names)
    return (f'<HeadingPairs><vt:vector size="2" baseType="variant"><vt:variant><vt:lpstr>{label}</vt:lpstr></vt:variant>'
            f'<vt:variant><vt:i4>{len(names)}</vt:i4></vt:variant></vt:vector></HeadingPairs>'
            f'<TitlesOfParts><vt:vector size="{len(names)}" baseType="lpstr">{items}</vt:vector></TitlesOfParts>')


def custom_props_xml(props: list[tuple[str, str]]) -> str:
    items = "".join(f'<property fmtid="{{D5CDD505-2E9C-101B-9397-08002B2CF9AE}}" pid="{i}" name="{x(n)}">'
                    f"<vt:lpwstr>{x(v)}</vt:lpwstr></property>" for i, (n, v) in enumerate(props, start=2))
    return HEAD + ('<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties" '
                   f'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">{items}</Properties>')


def theme_xml(name: str = "Office Theme") -> str:
    return HEAD + (f'<a:theme {A_NS} name="{name}"><a:themeElements><a:clrScheme name="Office"><a:dk1><a:sysClr '
                   'val="windowText" lastClr="000000"/></a:dk1><a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
                   '</a:clrScheme><a:fontScheme name="Office"><a:majorFont><a:latin typeface="Aptos Display"/>'
                   '</a:majorFont><a:minorFont><a:latin typeface="Aptos"/></a:minorFont></a:fontScheme>'
                   '<a:fmtScheme name="Office"/></a:themeElements></a:theme>')


def sharepoint_item(fields: str) -> list[tuple[str, str]]:
    """customXml/item1.xml as SharePoint writes a library's columns into an Office file (people fields included)."""
    item = HEAD + ('<p:properties xmlns:p="http://schemas.microsoft.com/office/2006/metadata/properties" '
                   'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                   'xmlns:pc="http://schemas.microsoft.com/office/infopath/2007/PartnerControls">'
                   f'<documentManagement>{fields}</documentManagement></p:properties>')
    props = HEAD + ('<ds:datastoreItem ds:itemID="{6A1F0C3E-2B4D-4E5F-9A7B-1C2D3E4F5A6B}" '
                    'xmlns:ds="http://schemas.openxmlformats.org/officeDocument/2006/customXml"><ds:schemaRefs>'
                    '<ds:schemaRef ds:uri="http://schemas.microsoft.com/office/2006/metadata/properties"/>'
                    '</ds:schemaRefs></ds:datastoreItem>')
    return [("customXml/item1.xml", item), ("customXml/itemProps1.xml", props),
            ("customXml/_rels/item1.xml.rels", rels(("rId1", "customXmlProps", "itemProps1.xml")))]


def chart_xml(title: str, categories: list[str], series: list[tuple[str, list]], sheet: str = "Sheet1",
              external: str | None = None) -> str:
    """A clustered column chart with its caches (series names, categories, values), as Office writes it."""
    cat_pts = "".join(f'<c:pt idx="{i}"><c:v>{x(c)}</c:v></c:pt>' for i, c in enumerate(categories))
    n = len(categories)
    sers = []
    for k, (name, values) in enumerate(series):
        col = "BCDEFGH"[k]
        val_pts = "".join(f'<c:pt idx="{i}"><c:v>{v}</c:v></c:pt>' for i, v in enumerate(values))
        sers.append(
            f'<c:ser><c:idx val="{k}"/><c:order val="{k}"/><c:tx><c:strRef><c:f>{x(sheet)}!${col}$1</c:f><c:strCache>'
            f'<c:ptCount val="1"/><c:pt idx="0"><c:v>{x(name)}</c:v></c:pt></c:strCache></c:strRef></c:tx>'
            f'<c:invertIfNegative val="0"/><c:cat><c:strRef><c:f>{x(sheet)}!$A$2:$A${n + 1}</c:f><c:strCache>'
            f'<c:ptCount val="{n}"/>{cat_pts}</c:strCache></c:strRef></c:cat><c:val><c:numRef>'
            f'<c:f>{x(sheet)}!${col}$2:${col}${n + 1}</c:f><c:numCache><c:formatCode>General</c:formatCode>'
            f'<c:ptCount val="{n}"/>{val_pts}</c:numCache></c:numRef></c:val></c:ser>')
    ext = f'<c:externalData r:id="{external}"><c:autoUpdate val="0"/></c:externalData>' if external else ""
    axes = ('<c:catAx><c:axId val="501234567"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/>'
            '<c:axPos val="b"/><c:crossAx val="501234568"/></c:catAx><c:valAx><c:axId val="501234568"/><c:scaling>'
            '<c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="l"/>'
            '<c:crossAx val="501234567"/></c:valAx>')
    return HEAD + (f'<c:chartSpace xmlns:c="{C_URI}" {A_NS} {R_NS}><c:date1904 val="0"/><c:lang val="en-US"/>'
                   '<c:roundedCorners val="0"/><c:chart><c:title><c:tx><c:rich><a:bodyPr/><a:p><a:r>'
                   f'<a:t>{x(title)}</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title>'
                   '<c:autoTitleDeleted val="0"/><c:plotArea><c:layout/><c:barChart><c:barDir val="col"/>'
                   f'<c:grouping val="clustered"/><c:varyColors val="0"/>{"".join(sers)}<c:gapWidth val="219"/>'
                   f'<c:axId val="501234567"/><c:axId val="501234568"/></c:barChart>{axes}</c:plotArea><c:legend>'
                   '<c:legendPos val="b"/><c:overlay val="0"/></c:legend><c:plotVisOnly val="1"/></c:chart>'
                   f'{ext}</c:chartSpace>')


CHART_STYLE = HEAD + ('<cs:chartStyle xmlns:cs="http://schemas.microsoft.com/office/drawing/2012/chartStyle" '
                      f'{A_NS} id="201"><cs:axisTitle><cs:lnRef idx="0"/><cs:fillRef idx="0"/><cs:effectRef idx="0"/>'
                      '<cs:fontRef idx="minor"><a:schemeClr val="tx1"><a:lumMod val="65000"/><a:lumOff val="35000"/>'
                      '</a:schemeClr></cs:fontRef><cs:defRPr sz="1000" kern="1200"/></cs:axisTitle></cs:chartStyle>')
CHART_COLORS = HEAD + ('<cs:colorStyle xmlns:cs="http://schemas.microsoft.com/office/drawing/2012/chartStyle" '
                       f'{A_NS} meth="cycle" id="10"><a:schemeClr val="accent1"/><a:schemeClr val="accent2"/>'
                       '<a:schemeClr val="accent3"/><cs:variation/></cs:colorStyle>')


def chart_parts(folder: str, title: str, categories, series, embedded: bytes | None,
                embedded_name: str = "Microsoft_Excel_Worksheet.xlsx") -> list[tuple[str, str | bytes]]:
    """chart1.xml with Office's style and colour parts; for Word and PowerPoint also the workbook Office embeds with
    the chart's data (Excel charts have no embedded workbook)."""
    items = [("rId1", "chartStyle", "style1.xml"), ("rId2", "chartColorStyle", "colors1.xml")]
    parts = [(f"{folder}/charts/chart1.xml", chart_xml(title, categories, series, external="rId3" if embedded else None)),
             (f"{folder}/charts/style1.xml", CHART_STYLE), (f"{folder}/charts/colors1.xml", CHART_COLORS)]
    if embedded is not None:
        items.append(("rId3", "package", f"../embeddings/{embedded_name}"))
        parts.append((f"{folder}/embeddings/{embedded_name}", embedded))
    parts.append((f"{folder}/charts/_rels/chart1.xml.rels", rels(*items)))
    return parts


# ------------------------------------------------------------------------------------------------------------ Word
W_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ' + R_NS + ' '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" ' + A_NS + ' '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
        'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
        'xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml"')
PIC_RID, CHART_RID = "rId15", "rId16"


def wr(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{x(text)}</w:t></w:r>'


def wpara(*inner: str, style: str | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f'<w:p w:rsidR="00A41C2E" w:rsidRDefault="00A41C2E">{ppr}{"".join(inner)}</w:p>'


def wp(text: str, style: str | None = None) -> str:
    return wpara(wr(text), style=style)


def wheading(level: int, text: str, bookmark: str | None = None, number: int = 0) -> str:
    if bookmark is None:
        return wp(text, f"Heading{level}")
    return wpara(f'<w:bookmarkStart w:id="{number}" w:name="{bookmark}"/>', wr(text),
                 f'<w:bookmarkEnd w:id="{number}"/>', style=f"Heading{level}")


def _fld(kind: str) -> str:
    return f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>'


def _instr(text: str) -> str:
    return f'<w:r><w:instrText xml:space="preserve">{x(text)}</w:instrText></w:r>'


def wtoc(entries: list[tuple[str, str, int]]) -> str:
    """A table of contents field (TOC with PAGEREF hyperlinks) inside its content control, as Word inserts it."""
    out = ['<w:sdt><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/><w:docPartUnique/>'
           '</w:docPartObj></w:sdtPr><w:sdtContent>', wp("Contents", "TOCHeading")]
    for i, (text, bookmark, page) in enumerate(entries):
        start = _fld("begin") + _instr(' TOC \\o "1-3" \\h \\z \\u ') + _fld("separate") if i == 0 else ""
        link = (f'<w:hyperlink w:anchor="{bookmark}" w:history="1">{wr(text)}<w:r><w:tab/></w:r>{_fld("begin")}'
                f'{_instr(f" PAGEREF {bookmark} \\h ")}{_fld("separate")}{wr(str(page))}{_fld("end")}</w:hyperlink>')
        out.append(wpara(start, link, _fld("end") if i == len(entries) - 1 else "", style="TOC1"))
    out.append("</w:sdtContent></w:sdt>")
    return "".join(out)


def wtable(rows: list[list]) -> str:
    grid = "".join('<w:gridCol w:w="1900"/>' for _ in rows[0])
    body = "".join("<w:tr>" + "".join(f'<w:tc><w:tcPr><w:tcW w:w="1900" w:type="dxa"/></w:tcPr>{wp(str(c))}</w:tc>'
                                      for c in row) + "</w:tr>" for row in rows)
    return ('<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="0" w:type="auto"/><w:tblLook w:val="04A0" '
            'w:firstRow="1" w:lastRow="0" w:firstColumn="1" w:lastColumn="0" w:noHBand="0" w:noVBand="1"/></w:tblPr>'
            f"<w:tblGrid>{grid}</w:tblGrid>{body}</w:tbl>")


def wfootref(number: int, kind: str = "footnote") -> str:
    style = "FootnoteReference" if kind == "footnote" else "EndnoteReference"
    return f'<w:r><w:rPr><w:rStyle w:val="{style}"/></w:rPr><w:{kind}Reference w:id="{number}"/></w:r>'


def wcomment(number: int, inner: str) -> str:
    return (f'<w:commentRangeStart w:id="{number}"/>{inner}<w:commentRangeEnd w:id="{number}"/>'
            f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr><w:commentReference w:id="{number}"/></w:r>')


def wins(number: int, author: str, date: str, text: str) -> str:
    return f'<w:ins w:id="{number}" w:author="{x(author)}" w:date="{date}">{wr(text)}</w:ins>'


def wdel(number: int, author: str, date: str, text: str) -> str:
    return (f'<w:del w:id="{number}" w:author="{x(author)}" w:date="{date}"><w:r>'
            f'<w:delText xml:space="preserve">{x(text)}</w:delText></w:r></w:del>')


def _inline(pid: int, name: str, descr: str, graphic: str) -> str:
    alt = f' descr="{x(descr)}"' if descr else ""
    return ('<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="1440000" cy="720000"/>'
            f'<wp:effectExtent l="0" t="0" r="0" b="0"/><wp:docPr id="{pid}" name="{name}"{alt}/>'
            '<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
            f'<a:graphic>{graphic}</a:graphic></wp:inline></w:drawing></w:r>')


def wpicture(descr: str) -> str:
    graphic = ('<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr>'
               f'<pic:cNvPr id="0" name="Picture 1" descr="{x(descr)}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill>'
               f'<a:blip r:embed="{PIC_RID}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm>'
               '<a:off x="0" y="0"/><a:ext cx="1440000" cy="720000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/>'
               '</a:prstGeom></pic:spPr></pic:pic></a:graphicData>')
    return _inline(1, "Picture 1", descr, graphic)


def wchart() -> str:
    graphic = (f'<a:graphicData uri="{C_URI}"><c:chart xmlns:c="{C_URI}" r:id="{CHART_RID}"/></a:graphicData>')
    return _inline(2, "Chart 1", "", graphic)


def _word_notes(tag: str, items: list[str]) -> str:
    cap = tag[0].upper() + tag[1:]
    out = [f'<w:{tag} w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:{tag}>',
           f'<w:{tag} w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:{tag}>']
    for number, text in enumerate(items, start=1):
        ref = f'<w:r><w:rPr><w:rStyle w:val="{cap}Reference"/></w:rPr><w:{tag}Ref/></w:r>'
        out.append(f'<w:{tag} w:id="{number}">{wpara(ref, wr(" " + text), style=f"{cap}Text")}</w:{tag}>')
    return HEAD + f'<w:{tag}s {W_NS}>{"".join(out)}</w:{tag}s>'


def word_settings(rng: random.Random, minimal: bool) -> str:
    rsids = "" if minimal else ("<w:rsids>" + "".join(f'<w:rsid w:val="{rng.getrandbits(32):08X}"/>' for _ in range(6))
                                + "</w:rsids>")
    return HEAD + (f'<w:settings {W_NS}><w:zoom w:percent="100"/><w:defaultTabStop w:val="720"/>'
                   '<w:characterSpacingControl w:val="doNotCompress"/><w:footnotePr><w:footnote w:id="-1"/>'
                   f'<w:footnote w:id="0"/></w:footnotePr>{rsids}<w:themeFontLang w:val="en-AU"/>'
                   '<w:decimalSymbol w:val="."/><w:listSeparator w:val=","/></w:settings>')


NUMBERING = HEAD + (f'<w:numbering {W_NS}><w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>'
                    '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/>'
                    '<w:lvlJc w:val="left"/></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/>'
                    '</w:num></w:numbering>')
WORD_STYLES = HEAD + (f'<w:styles {W_NS}><w:docDefaults/><w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
                      '<w:name w:val="Normal"/></w:style><w:style w:type="paragraph" w:styleId="Heading1">'
                      '<w:name w:val="heading 1"/></w:style></w:styles>')
WORD_FONTS = HEAD + f'<w:fonts {W_NS}><w:font w:name="Aptos"><w:charset w:val="00"/></w:font></w:fonts>'
WORD_WEB = HEAD + f'<w:webSettings {W_NS}><w:optimizeForBrowser/><w:allowPNG/></w:webSettings>'


def make_docx(rng: random.Random, *, title: str, creator: str, last_by: str, created: str, modified: str,
              body: list[str], header: list[str] = (), footer: list[str] = (), footnotes: list[str] = (),
              endnotes: list[str] = (), comments: list[tuple[str, str, str]] = (), picture: bool = False,
              chart: tuple | None = None, custom: list[tuple[str, str]] = (), sharepoint: str | None = None,
              minimal: bool = False) -> bytes:
    """A Word document. ``comments``: (author, initials, text). ``chart``: (title, categories, series)."""
    footer_xml = list(footer)
    if footer_xml:      # the last footer paragraph carries the PAGE field, as Word's "Page X" footer does
        footer_xml[-1] = footer_xml[-1][:-6] + '<w:fldSimple w:instr=" PAGE "><w:r><w:t>1</w:t></w:r></w:fldSimple></w:p>'
    items = [("rId1", "styles", "styles.xml"), ("rId2", "settings", "settings.xml"),
             ("rId3", "webSettings", "webSettings.xml"), ("rId4", "fontTable", "fontTable.xml"),
             ("rId5", "theme", "theme/theme1.xml")]
    parts: list[tuple[str, str | bytes]] = [
        ("word/styles.xml", WORD_STYLES), ("word/settings.xml", word_settings(rng, minimal)),
        ("word/webSettings.xml", WORD_WEB), ("word/fontTable.xml", WORD_FONTS), ("word/theme/theme1.xml", theme_xml())]
    if not minimal:
        items.append(("rId6", "numbering", "numbering.xml"))
        parts.append(("word/numbering.xml", NUMBERING))
    if footnotes or endnotes:
        items += [("rId7", "footnotes", "footnotes.xml"), ("rId8", "endnotes", "endnotes.xml")]
        parts += [("word/footnotes.xml", _word_notes("footnote", list(footnotes))),
                  ("word/endnotes.xml", _word_notes("endnote", list(endnotes)))]
    sect = ""
    if header:
        items.append(("rId9", "header", "header1.xml"))
        parts.append(("word/header1.xml", HEAD + f'<w:hdr {W_NS}>{"".join(header)}</w:hdr>'))
        sect += '<w:headerReference w:type="default" r:id="rId9"/>'
    if footer_xml:
        items.append(("rId10", "footer", "footer1.xml"))
        parts.append(("word/footer1.xml", HEAD + f'<w:ftr {W_NS}>{"".join(footer_xml)}</w:ftr>'))
        sect += '<w:footerReference w:type="default" r:id="rId10"/>'
    if comments:
        para_ids = [f"{0x1A2B3C01 + i:08X}" for i in range(len(comments))]
        body_c = "".join(
            f'<w:comment w:id="{i}" w:author="{x(a)}" w:date="2026-12-0{1 + i % 8}T10:1{i % 10}:00Z" w:initials="{x(ini)}">'
            f'<w:p w14:paraId="{para_ids[i]}" w14:textId="77777777"><w:r><w:annotationRef/></w:r>{wr(t)}</w:p></w:comment>'
            for i, (a, ini, t) in enumerate(comments))
        authors = list(dict.fromkeys(a for a, _, _ in comments))
        w16 = 'xmlns:w16cid="http://schemas.microsoft.com/office/word/2016/wordml/cid"'
        items += [("rId11", "comments", "comments.xml"), ("rId12", "commentsExtended", "commentsExtended.xml"),
                  ("rId13", "commentsIds", "commentsIds.xml"), ("rId14", "people", "people.xml")]
        parts += [
            ("word/comments.xml", HEAD + f"<w:comments {W_NS}>{body_c}</w:comments>"),
            ("word/commentsExtended.xml", HEAD + f"<w15:commentsEx {W_NS}>" + "".join(
                f'<w15:commentEx w15:paraId="{p}" w15:done="0"/>' for p in para_ids) + "</w15:commentsEx>"),
            ("word/commentsIds.xml", HEAD + f"<w16cid:commentsIds {w16}>" + "".join(
                f'<w16cid:commentId w16cid:paraId="{p}" w16cid:durableId="{0x2A3B4C5D + i:08X}"/>'
                for i, p in enumerate(para_ids)) + "</w16cid:commentsIds>"),
            ("word/people.xml", HEAD + f"<w15:people {W_NS}>" + "".join(
                f'<w15:person w15:author="{x(a)}"><w15:presenceInfo w15:providerId="None" w15:userId="{x(a)}"/>'
                "</w15:person>" for a in authors) + "</w15:people>")]
    if picture:
        items.append((PIC_RID, "image", "media/image1.png"))
        parts.append(("word/media/image1.png", png(16, 8)))
    if chart is not None:
        chart_title, categories, series = chart
        items.append((CHART_RID, "chart", "charts/chart1.xml"))
        embedded = simple_xlsx([["Category"] + [s[0] for s in series]]
                               + [[c] + [s[1][i] for s in series] for i, c in enumerate(categories)])
        parts += chart_parts("word", chart_title, categories, series, embedded)
    root_items = [("rId1", "officeDocument", "word/document.xml"), ("rId2", "core", "docProps/core.xml"),
                  ("rId3", "app", "docProps/app.xml")]
    if custom:
        root_items.append(("rId4", "custom", "docProps/custom.xml"))
    if sharepoint is not None:
        items.append(("rId17", "customXml", "../customXml/item1.xml"))
    sect += ('<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
             'w:header="708" w:footer="708" w:gutter="0"/><w:cols w:space="708"/><w:docGrid w:linePitch="360"/>')
    document = HEAD + f'<w:document {W_NS}><w:body>{"".join(body)}<w:sectPr>{sect}</w:sectPr></w:body></w:document>'
    words = sum(len(re.sub(r"<[^>]+>", " ", b).split()) for b in body)
    out = [("_rels/.rels", rels(*root_items)), ("word/document.xml", document),
           ("word/_rels/document.xml.rels", rels(*items))] + parts
    if sharepoint is not None:
        out += sharepoint_item(sharepoint)
    out += [("docProps/core.xml", core_xml(title, creator, last_by, created, modified)),
            ("docProps/app.xml", app_xml("Microsoft Office Word", f"<Template>Normal.dotm</Template><Pages>3</Pages>"
                                         f"<Words>{words}</Words>"))]
    if custom:
        out.append(("docProps/custom.xml", custom_props_xml(list(custom))))
    return ooxml(out, "wordprocessingml")


# ----------------------------------------------------------------------------------------------------------- Excel
S_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" ' + R_NS


@dataclass
class F:
    """A formula cell with the value Excel cached for it."""
    formula: str
    cached: object


def col_letter(number: int) -> str:
    out = ""
    while number:
        number, rest = divmod(number - 1, 26)
        out = chr(65 + rest) + out
    return out


class _Shared:
    def __init__(self):
        self.items: list[str] = []
        self.index: dict[str, int] = {}
        self.count = 0

    def id(self, text: str) -> int:
        self.count += 1
        if text not in self.index:
            self.index[text] = len(self.items)
            self.items.append(text)
        return self.index[text]

    def xml(self) -> str:
        body = "".join(f'<si><t xml:space="preserve">{x(t)}</t></si>' for t in self.items)
        return HEAD + f'<sst {S_NS} count="{self.count}" uniqueCount="{len(self.items)}">{body}</sst>'


def _cell(ref: str, value, shared: _Shared) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, F):
        kind = ' t="str"' if isinstance(value.cached, str) else ""
        return f'<c r="{ref}"{kind}><f>{x(value.formula)}</f><v>{x(value.cached)}</v></c>'
    if isinstance(value, (int, float)):
        return f'<c r="{ref}"><v>{value}</v></c>'
    return f'<c r="{ref}" t="s"><v>{shared.id(str(value))}</v></c>'


def sheet_xml(sheet: dict, shared: _Shared, rids: dict[str, str], selected: bool) -> str:
    rows = sheet["rows"]
    width = max(len(r) for r in rows)
    out = [HEAD, f'<worksheet {S_NS}><dimension ref="A1:{col_letter(width)}{len(rows)}"/><sheetViews>'
                 f'<sheetView{" tabSelected=" + chr(34) + "1" + chr(34) if selected else ""} workbookViewId="0"/>'
                 '</sheetViews><sheetFormatPr defaultRowHeight="15"/><cols>']
    hidden = set(sheet.get("hidden_cols", ()))
    for col in range(1, width + 1):
        flag = ' hidden="1"' if col in hidden else ""
        out.append(f'<col min="{col}" max="{col}" width="{18 if col > 1 else 14}" customWidth="1"{flag}/>')
    out.append("</cols><sheetData>")
    for r, row in enumerate(rows, start=1):
        cells = "".join(_cell(f"{col_letter(c)}{r}", v, shared) for c, v in enumerate(row, start=1))
        out.append(f'<row r="{r}" spans="1:{width}">{cells}</row>')
    out.append("</sheetData>")
    if sheet.get("autofilter") and "table" not in sheet:
        out.append(f'<autoFilter ref="A1:{col_letter(width)}{len(rows)}"/>')
    for priority, (sqref, formula) in enumerate(sheet.get("cond", ()), start=1):
        out.append(f'<conditionalFormatting sqref="{sqref}"><cfRule type="expression" dxfId="{priority - 1}" '
                   f'priority="{priority}"><formula>{x(formula)}</formula></cfRule></conditionalFormatting>')
    if sheet.get("validations"):
        out.append(f'<dataValidations count="{len(sheet["validations"])}">')
        for v in sheet["validations"]:
            out.append(f'<dataValidation type="list" allowBlank="1" showInputMessage="1" showErrorMessage="1" '
                       f'promptTitle="{x(v["title"])}" prompt="{x(v["prompt"])}" sqref="{v["sqref"]}">'
                       f'<formula1>{x(v["formula"])}</formula1></dataValidation>')
        out.append("</dataValidations>")
    out.append('<pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" footer="0.3"/>')
    out.append(f'<pageSetup paperSize="9" orientation="landscape" r:id="{rids["printer"]}"/>' if "printer" in rids
               else '<pageSetup paperSize="9" orientation="landscape"/>')
    if sheet.get("header_footer"):
        head, foot = sheet["header_footer"]
        out.append(f"<headerFooter><oddHeader>{x(head)}</oddHeader><oddFooter>{x(foot)}</oddFooter></headerFooter>")
    if "drawing" in rids:
        out.append(f'<drawing r:id="{rids["drawing"]}"/>')
    if "vml" in rids:
        out.append(f'<legacyDrawing r:id="{rids["vml"]}"/>')
    if "table" in rids:
        out.append(f'<tableParts count="1"><tablePart r:id="{rids["table"]}"/></tableParts>')
    out.append("</worksheet>")
    return "".join(out)


def _vml(count: int) -> str:
    shapes = "".join(
        f'<v:shape id="_x0000_s{1025 + i}" type="#_x0000_t202" style="position:absolute;margin-left:59.25pt;'
        'margin-top:1.5pt;width:108pt;height:59.25pt;z-index:1;visibility:hidden" fillcolor="#ffffe1" '
        'o:insetmode="auto"><v:fill color2="#ffffe1"/><v:shadow on="t" color="black" obscured="t"/>'
        '<v:path o:connecttype="none"/><v:textbox style="mso-direction-alt:auto"><div style="text-align:left"></div>'
        '</v:textbox><x:ClientData ObjectType="Note"><x:MoveWithCells/><x:SizeWithCells/>'
        f'<x:Anchor>3, 15, 0, 2, 5, 15, 4, 6</x:Anchor><x:AutoFill>False</x:AutoFill><x:Row>{1 + i}</x:Row>'
        '<x:Column>2</x:Column></x:ClientData></v:shape>' for i in range(count))
    return ('<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" '
            'xmlns:x="urn:schemas-microsoft-com:office:excel"><o:shapelayout v:ext="edit"><o:idmap v:ext="edit" '
            'data="1"/></o:shapelayout><v:shapetype id="_x0000_t202" coordsize="21600,21600" o:spt="202" '
            'path="m,l,21600r21600,l21600,xe"><v:stroke joinstyle="miter"/><v:path gradientshapeok="t" '
            f'o:connecttype="rect"/></v:shapetype>{shapes}</xml>')


def _xl_comments(comments: list[tuple[str, str, str]]) -> str:
    """Legacy (note) comments; Excel starts each note's text with its author's name in bold."""
    authors = list(dict.fromkeys(a for _, a, _ in comments))
    body = "".join(
        f'<comment ref="{ref}" authorId="{authors.index(a)}"><text><r><rPr><b/><sz val="9"/><rFont val="Tahoma"/>'
        f'</rPr><t>{x(a)}:</t></r><r><rPr><sz val="9"/><rFont val="Tahoma"/></rPr><t xml:space="preserve">\n{x(t)}'
        "</t></r></text></comment>" for ref, a, t in comments)
    names = "".join(f"<author>{x(a)}</author>" for a in authors)
    return HEAD + f'<comments {S_NS}><authors>{names}</authors><commentList>{body}</commentList></comments>'


def _xl_drawing() -> str:
    return HEAD + ('<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
                   f'{A_NS}><xdr:twoCellAnchor editAs="oneCell"><xdr:from><xdr:col>7</xdr:col><xdr:colOff>0</xdr:colOff>'
                   '<xdr:row>1</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:to><xdr:col>15</xdr:col>'
                   '<xdr:colOff>0</xdr:colOff><xdr:row>18</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>'
                   '<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="2" name="Chart 1"/>'
                   '<xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
                   f'</xdr:xfrm><a:graphic><a:graphicData uri="{C_URI}"><c:chart xmlns:c="{C_URI}" {R_NS} r:id="rId1"/>'
                   '</a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor></xdr:wsDr>')


def _pivot(spec: dict) -> list[tuple[str, str]]:
    """A pivot cache (definition and records: a full copy of the source rows) and a pivot table that uses it.
    spec: source_sheet, source_ref, fields [(name, [values] | None for numbers)], records [tuple of values],
    row_field, data_field, data_name, location, refreshed_by."""
    fields_xml = []
    for name, values in spec["fields"]:
        if values is None:
            numbers = [r[len(fields_xml)] for r in spec["records"]]
            fields_xml.append(f'<cacheField name="{x(name)}" numFmtId="0"><sharedItems containsSemiMixedTypes="0" '
                              f'containsString="0" containsNumber="1" minValue="{min(numbers)}" '
                              f'maxValue="{max(numbers)}"/></cacheField>')
        else:
            items = "".join(f'<s v="{x(v)}"/>' for v in values)
            fields_xml.append(f'<cacheField name="{x(name)}" numFmtId="0"><sharedItems count="{len(values)}">'
                              f"{items}</sharedItems></cacheField>")
    definition = HEAD + (
        f'<pivotCacheDefinition {S_NS} r:id="rId1" refreshedBy="{x(spec["refreshed_by"])}" refreshedDate="46356.41" '
        f'createdVersion="8" refreshedVersion="8" minRefreshableVersion="3" recordCount="{len(spec["records"])}">'
        f'<cacheSource type="worksheet"><worksheetSource ref="{spec["source_ref"]}" sheet="{x(spec["source_sheet"])}"/>'
        f'</cacheSource><cacheFields count="{len(fields_xml)}">{"".join(fields_xml)}</cacheFields></pivotCacheDefinition>')
    records = []
    for record in spec["records"]:
        cells = []
        for (name, values), value in zip(spec["fields"], record):
            cells.append(f'<n v="{value}"/>' if values is None else f'<x v="{values.index(value)}"/>')
        records.append(f"<r>{''.join(cells)}</r>")
    records_xml = HEAD + f'<pivotCacheRecords {S_NS} count="{len(records)}">{"".join(records)}</pivotCacheRecords>'
    pivot_fields = []
    for index, (name, values) in enumerate(spec["fields"]):
        if index == spec["row_field"]:
            items = "".join(f'<item x="{i}"/>' for i in range(len(values))) + '<item t="default"/>'
            pivot_fields.append(f'<pivotField axis="axisRow" showAll="0"><items count="{len(values) + 1}">{items}'
                                "</items></pivotField>")
        elif index == spec["data_field"]:
            pivot_fields.append('<pivotField dataField="1" showAll="0"/>')
        else:
            pivot_fields.append('<pivotField showAll="0"/>')
    table = HEAD + (
        f'<pivotTableDefinition xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" name="PivotTable1" '
        'cacheId="1" applyNumberFormats="0" applyBorderFormats="0" applyFontFormats="0" applyPatternFormats="0" '
        'applyAlignmentFormats="0" applyWidthHeightFormats="1" dataCaption="Values" updatedVersion="8" '
        'minRefreshableVersion="3" useAutoFormatting="1" itemPrintTitles="1" createdVersion="8" indent="0" '
        f'outline="1" outlineData="1" multipleFieldFilters="0"><location ref="{spec["location"]}" firstHeaderRow="1" '
        f'firstDataRow="1" firstDataCol="1"/><pivotFields count="{len(pivot_fields)}">{"".join(pivot_fields)}'
        f'</pivotFields><rowFields count="1"><field x="{spec["row_field"]}"/></rowFields><colItems count="1"><i/>'
        f'</colItems><dataFields count="1"><dataField name="{x(spec["data_name"])}" fld="{spec["data_field"]}" '
        'baseField="0" baseItem="0"/></dataFields><pivotTableStyleInfo name="PivotStyleLight16" showRowHeaders="1" '
        'showColHeaders="1" showRowStripes="0" showColStripes="0" showLastColumn="1"/></pivotTableDefinition>')
    return [("xl/pivotCache/pivotCacheDefinition1.xml", definition),
            ("xl/pivotCache/_rels/pivotCacheDefinition1.xml.rels",
             rels(("rId1", "pivotCacheRecords", "pivotCacheRecords1.xml"))),
            ("xl/pivotCache/pivotCacheRecords1.xml", records_xml),
            ("xl/pivotTables/pivotTable1.xml", table),
            ("xl/pivotTables/_rels/pivotTable1.xml.rels",
             rels(("rId1", "pivotCacheDefinition", "../pivotCache/pivotCacheDefinition1.xml")))]


XL_STYLES = HEAD + (f'<styleSheet {S_NS}><fonts count="1"><font><sz val="11"/><name val="Aptos Narrow"/></font></fonts>'
                    '<fills count="1"><fill><patternFill patternType="none"/></fill></fills><borders count="1"><border/>'
                    '</borders><cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellXfs>'
                    '<dxfs count="2"><dxf><font><color rgb="FF9C0006"/></font></dxf><dxf><font><b/></font></dxf></dxfs>'
                    '</styleSheet>')


def make_xlsx(*, title: str, creator: str, last_by: str, created: str, modified: str, sheets: list[dict],
              defined: list[tuple] = (), pivot: dict | None = None, thumbnail_wmf: bool = False,
              custom: list[tuple[str, str]] = (), minimal: bool = False) -> bytes:
    """A workbook. Each sheet: name, rows, and optionally state, hidden_cols, autofilter, cond, validations,
    header_footer, printer, table (name, display), comments [(ref, author, text)], chart (title, cats, series),
    pivot (True: the pivot table sits on this sheet). ``defined``: (name, ref, hidden, local sheet index or None)."""
    shared = _Shared()
    parts: list[tuple[str, str | bytes]] = []
    wb_items, sheet_tags = [], []
    printer_n = table_n = comments_n = drawing_n = 0
    for index, sheet in enumerate(sheets, start=1):
        rid = f"rId{index}"
        wb_items.append((rid, "worksheet", f"worksheets/sheet{index}.xml"))
        state = f' state="{sheet["state"]}"' if sheet.get("state") else ""
        sheet_tags.append(f'<sheet name="{x(sheet["name"])}" sheetId="{index}"{state} r:id="{rid}"/>')
        items, rids = [], {}
        if sheet.get("printer"):
            printer_n += 1
            rids["printer"] = f"rId{len(items) + 1}"
            items.append((rids["printer"], "printerSettings", f"../printerSettings/printerSettings{printer_n}.bin"))
            parts.append((f"xl/printerSettings/printerSettings{printer_n}.bin", devmode()))
        if sheet.get("table"):
            table_n += 1
            name, display = sheet["table"]
            rids["table"] = f"rId{len(items) + 1}"
            items.append((rids["table"], "table", f"../tables/table{table_n}.xml"))
            header = sheet["rows"][0]
            ref = f"A1:{col_letter(len(header))}{len(sheet['rows'])}"
            columns = "".join(f'<tableColumn id="{i}" name="{x(h)}"/>' for i, h in enumerate(header, start=1))
            parts.append((f"xl/tables/table{table_n}.xml", HEAD + (
                f'<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" id="{table_n}" '
                f'name="{name}" displayName="{display}" ref="{ref}" totalsRowShown="0"><autoFilter ref="{ref}"/>'
                f'<tableColumns count="{len(header)}">{columns}</tableColumns><tableStyleInfo name="TableStyleMedium2" '
                'showFirstColumn="0" showLastColumn="0" showRowStripes="1" showColumnStripes="0"/></table>')))
        if sheet.get("comments"):
            comments_n += 1
            rids["vml"] = f"rId{len(items) + 1}"
            items.append((rids["vml"], "vmlDrawing", f"../drawings/vmlDrawing{comments_n}.vml"))
            items.append((f"rId{len(items) + 1}", "comments", f"../comments{comments_n}.xml"))
            parts += [(f"xl/drawings/vmlDrawing{comments_n}.vml", _vml(len(sheet["comments"]))),
                      (f"xl/comments{comments_n}.xml", _xl_comments(sheet["comments"]))]
        if sheet.get("chart"):
            drawing_n += 1
            rids["drawing"] = f"rId{len(items) + 1}"
            items.append((rids["drawing"], "drawing", f"../drawings/drawing{drawing_n}.xml"))
            chart_title, categories, series = sheet["chart"]
            parts += [(f"xl/drawings/drawing{drawing_n}.xml", _xl_drawing()),
                      (f"xl/drawings/_rels/drawing{drawing_n}.xml.rels",
                       rels(("rId1", "chart", f"../charts/chart{drawing_n}.xml")))]
            parts += chart_parts("xl", chart_title, categories, series, None)
        if sheet.get("pivot") and pivot is not None:
            items.append((f"rId{len(items) + 1}", "pivotTable", "../pivotTables/pivotTable1.xml"))
        parts.insert(0, (f"xl/worksheets/sheet{index}.xml", sheet_xml(sheet, shared, rids, index == 1)))
        if items:
            parts.append((f"xl/worksheets/_rels/sheet{index}.xml.rels", rels(*items)))
    n = len(sheets)
    wb_items += [(f"rId{n + 1}", "theme", "theme/theme1.xml"), (f"rId{n + 2}", "styles", "styles.xml"),
                 (f"rId{n + 3}", "sharedStrings", "sharedStrings.xml")]
    names = ""
    if defined:
        names = "<definedNames>" + "".join(
            f'<definedName name="{x(name)}"{"" if local is None else f" localSheetId={chr(34)}{local}{chr(34)}"}'
            f'{" hidden=" + chr(34) + "1" + chr(34) if hidden else ""}>{x(ref)}</definedName>'
            for name, ref, hidden, local in defined) + "</definedNames>"
    caches = ""
    if pivot is not None:
        wb_items.append((f"rId{n + 4}", "pivotCacheDefinition", "pivotCache/pivotCacheDefinition1.xml"))
        caches = f'<pivotCaches><pivotCache cacheId="1" r:id="rId{n + 4}"/></pivotCaches>'
        parts += _pivot(pivot)
    workbook = HEAD + (f'<workbook {S_NS}><fileVersion appName="xl" lastEdited="7" lowestEdited="7" rupBuild="28228"/>'
                       '<workbookPr defaultThemeVersion="202300"/><bookViews><workbookView xWindow="-110" '
                       'yWindow="-110" windowWidth="38620" windowHeight="21100"/></bookViews>'
                       f'<sheets>{"".join(sheet_tags)}</sheets>{names}<calcPr calcId="191029"/>{caches}</workbook>')
    root = [("rId1", "officeDocument", "xl/workbook.xml"), ("rId2", "core", "docProps/core.xml"),
            ("rId3", "app", "docProps/app.xml")]
    if thumbnail_wmf:
        root.append(("rId4", "thumbnail", "docProps/thumbnail.wmf"))
    if custom:
        root.append(("rId5", "custom", "docProps/custom.xml"))
    shared_xml = None
    sheet_parts = [p for p in parts if p[0].startswith("xl/worksheets/sheet")]
    sheet_parts.sort(key=lambda p: int(re.search(r"(\d+)\.xml$", p[0]).group(1)))
    other_parts = [p for p in parts if not p[0].startswith("xl/worksheets/sheet")]
    shared_xml = shared.xml()       # after every sheet was written, so every string is in it
    out = [("_rels/.rels", rels(*root)), ("xl/workbook.xml", workbook),
           ("xl/_rels/workbook.xml.rels", rels(*wb_items))] + sheet_parts + [
        ("xl/theme/theme1.xml", theme_xml()), ("xl/styles.xml", XL_STYLES), ("xl/sharedStrings.xml", shared_xml)]
    out += other_parts
    if not minimal and any(isinstance(v, F) for s in sheets for row in s["rows"] for v in row):
        chain = "".join(f'<c r="{col_letter(c)}{r}" i="{i}"/>' for i, s in enumerate(sheets, start=1)
                        for r, row in enumerate(s["rows"], start=1) for c, v in enumerate(row, start=1)
                        if isinstance(v, F))
        out.append(("xl/calcChain.xml", HEAD + f'<calcChain {S_NS}>{chain}</calcChain>'))
    out += [("docProps/core.xml", core_xml(title, creator, last_by, created, modified)),
            ("docProps/app.xml", app_xml("Microsoft Excel", titles_of_parts("Worksheets", [s["name"] for s in sheets])))]
    if thumbnail_wmf:
        out.append(("docProps/thumbnail.wmf", wmf()))
    if custom:
        out.append(("docProps/custom.xml", custom_props_xml(list(custom))))
    return ooxml(out, "spreadsheetml")


def simple_xlsx(rows: list[list]) -> bytes:
    """The small workbook Office embeds beside a Word or PowerPoint chart (the chart's own data)."""
    return make_xlsx(title="", creator="", last_by="", created="2026-11-30T09:00:00Z", modified="2026-11-30T09:00:00Z",
                     sheets=[{"name": "Sheet1", "rows": rows}], minimal=True)


# ------------------------------------------------------------------------------------------------------ PowerPoint
P_NS = f'{A_NS} {R_NS} xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'


def psp(sid: int, name: str, paras: list[str] | None, ph: str | None = None, idx: int | None = None,
        y: int = 365125) -> str:
    ph_xml = (f'<p:ph type="{ph}"' + (f' idx="{idx}"' if idx is not None else "") + "/>") if ph else ""
    geometry = "" if ph else '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
    text = ""
    if paras is not None:
        text = "<p:txBody><a:bodyPr/><a:lstStyle/>" + "".join(
            f'<a:p><a:r><a:rPr lang="en-AU" dirty="0"/><a:t>{x(t)}</a:t></a:r></a:p>' for t in paras) + "</p:txBody>"
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="{x(name)}"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            f'<p:nvPr>{ph_xml}</p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="838200" y="{y}"/>'
            f'<a:ext cx="10515600" cy="1325563"/></a:xfrm>{geometry}</p:spPr>{text}</p:sp>')


def pgroup(gid: int, name: str, shapes: list[str]) -> str:
    return (f'<p:grpSp><p:nvGrpSpPr><p:cNvPr id="{gid}" name="{x(name)}"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="838200" y="2400000"/><a:ext cx="9000000" cy="1200000"/>'
            '<a:chOff x="838200" y="2400000"/><a:chExt cx="9000000" cy="1200000"/></a:xfrm></p:grpSpPr>'
            f'{"".join(shapes)}</p:grpSp>')


def ppic(pid: int, name: str, rid: str, descr: str) -> str:
    return (f'<p:pic><p:nvPicPr><p:cNvPr id="{pid}" name="{x(name)}" descr="{x(descr)}"/><p:cNvPicPr>'
            '<a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill>'
            f'<a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill><p:spPr><a:xfrm>'
            '<a:off x="10800000" y="6000000"/><a:ext cx="1100000" cy="550000"/></a:xfrm><a:prstGeom prst="rect">'
            '<a:avLst/></a:prstGeom></p:spPr></p:pic>')


def ptable(fid: int, rows: list[list]) -> str:
    grid = "".join('<a:gridCol w="2438400"/>' for _ in rows[0])
    trs = "".join('<a:tr h="370840">' + "".join(
        f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-AU"/><a:t>{x(c)}</a:t></a:r></a:p>'
        '</a:txBody><a:tcPr/></a:tc>' for c in row) + "</a:tr>" for row in rows)
    return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{fid}" name="Table {fid}"/><p:cNvGraphicFramePr>'
            '<a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr><p:xfrm>'
            '<a:off x="838200" y="1825625"/><a:ext cx="9753600" cy="1483360"/></p:xfrm><a:graphic>'
            '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr firstRow="1" '
            'bandRow="1"><a:tableStyleId>{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}</a:tableStyleId></a:tblPr>'
            f'<a:tblGrid>{grid}</a:tblGrid>{trs}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')


def pchart(fid: int, rid: str) -> str:
    return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{fid}" name="Chart {fid}"/><p:cNvGraphicFramePr/>'
            '<p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="838200" y="1825625"/><a:ext cx="9753600" cy="4351338"/>'
            f'</p:xfrm><a:graphic><a:graphicData uri="{C_URI}"><c:chart xmlns:c="{C_URI}" r:id="{rid}"/>'
            '</a:graphicData></a:graphic></p:graphicFrame>')


def _sptree(shapes: list[str]) -> str:
    return ('<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr>'
            '<a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm>'
            f'</p:grpSpPr>{"".join(shapes)}</p:spTree>')


CLR_MAP = ('<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" '
           'accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>')
LAYOUTS = [("title", "Title Slide"), ("obj", "Title and Content"), ("titleOnly", "Title Only")]


def make_pptx(*, title: str, creator: str, last_by: str, created: str, modified: str, slides: list[dict],
              master_logo: bool = False, comment_authors: list[tuple[str, str]] = (), printer: bool = False,
              thumbnail: bool = True) -> bytes:
    """A deck with a slide master, three layouts, a notes master. Each slide: layout (0-2), title, and optionally
    bullets, group (name, [texts]), table rows, picture alt text, chart (title, cats, series), notes [texts],
    hidden, comments [(author index from 1, text)]."""
    parts: list[tuple[str, str | bytes]] = []
    master_shapes = [psp(2, "Title Placeholder 1", ["Click to edit Master title style"], "title"),
                     psp(3, "Text Placeholder 2", ["Click to edit Master text styles", "Second level", "Third level"],
                         "body", 1, 1825625),
                     psp(4, "Footer Placeholder 3", [ORG], "ftr", 11, 6356350),
                     psp(5, "Slide Number Placeholder 4", ["‹#›"], "sldNum", 12, 6356350)]
    master_rels = [(f"rId{i}", "slideLayout", f"../slideLayouts/slideLayout{i}.xml") for i in range(1, 4)]
    master_rels.append(("rId4", "theme", "../theme/theme1.xml"))
    if master_logo:
        master_shapes.append(ppic(6, "Logo", "rId5", "Institute logo"))
        master_rels.append(("rId5", "image", "../media/image1.png"))
        parts.append(("ppt/media/image1.png", png(24, 12)))
    layout_ids = "".join(f'<p:sldLayoutId id="{2147483649 + i}" r:id="rId{i + 1}"/>' for i in range(3))
    parts.append(("ppt/slideMasters/slideMaster1.xml", HEAD + (
        f'<p:sldMaster {P_NS}><p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>'
        f'{_sptree(master_shapes)}</p:cSld>{CLR_MAP}<p:sldLayoutIdLst>{layout_ids}</p:sldLayoutIdLst><p:txStyles>'
        '<p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>')))
    parts.append(("ppt/slideMasters/_rels/slideMaster1.xml.rels", rels(*master_rels)))
    for i, (kind, name) in enumerate(LAYOUTS, start=1):
        shapes = [psp(2, "Title 1", ["Click to edit Master title style"], "ctrTitle" if kind == "title" else "title")]
        if kind != "titleOnly":
            shapes.append(psp(3, "Subtitle 2" if kind == "title" else "Content Placeholder 2",
                              ["Click to edit Master subtitle style" if kind == "title" else "Click to edit Master text styles"],
                              "subTitle" if kind == "title" else None, 1, 1825625))
        parts.append((f"ppt/slideLayouts/slideLayout{i}.xml", HEAD + (
            f'<p:sldLayout {P_NS} type="{kind}" preserve="1"><p:cSld name="{name}">{_sptree(shapes)}</p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>')))
        parts.append((f"ppt/slideLayouts/_rels/slideLayout{i}.xml.rels",
                       rels(("rId1", "slideMaster", "../slideMasters/slideMaster1.xml"))))
    media = 1 if master_logo else 0
    charts = 0
    comment_parts = 0
    for number, slide in enumerate(slides, start=1):
        shapes = [psp(2, "Title 1", [slide["title"]], "ctrTitle" if slide["layout"] == 0 else "title")]
        items = [("rId1", "slideLayout", f"../slideLayouts/slideLayout{slide['layout'] + 1}.xml")]
        if slide.get("bullets"):
            shapes.append(psp(3, "Content Placeholder 2", slide["bullets"], "body", 1, 1825625))
        if slide.get("group"):
            group_name, texts = slide["group"]
            shapes.append(pgroup(10, group_name, [psp(11 + i, f"Rectangle {11 + i}", [t]) for i, t in enumerate(texts)]))
        if slide.get("table"):
            shapes.append(ptable(20, slide["table"]))
        if slide.get("picture"):
            media += 1
            rid = f"rId{len(items) + 1}"
            items.append((rid, "image", f"../media/image{media}.png"))
            parts.append((f"ppt/media/image{media}.png", png(20, 16, (120, 100, 90))))
            shapes.append(ppic(30, f"Picture {media}", rid, slide["picture"]))
        if slide.get("chart"):
            charts += 1
            rid = f"rId{len(items) + 1}"
            items.append((rid, "chart", "../charts/chart1.xml"))
            chart_title, categories, series = slide["chart"]
            embedded = simple_xlsx([["Category"] + [s[0] for s in series]]
                                   + [[c] + [s[1][i] for s in series] for i, c in enumerate(categories)])
            parts += chart_parts("ppt", chart_title, categories, series, embedded)
            shapes.append(pchart(40, rid))
        if slide.get("notes") is not None:
            items.append((f"rId{len(items) + 1}", "notesSlide", f"../notesSlides/notesSlide{number}.xml"))
            notes = [psp(2, "Slide Image Placeholder 1", None, "sldImg"),
                     psp(3, "Notes Placeholder 2", slide["notes"], "body", 1)]
            parts.append((f"ppt/notesSlides/notesSlide{number}.xml", HEAD + (
                f'<p:notes {P_NS}><p:cSld>{_sptree(notes)}</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
                "</p:notes>")))
            parts.append((f"ppt/notesSlides/_rels/notesSlide{number}.xml.rels",
                          rels(("rId1", "notesMaster", "../notesMasters/notesMaster1.xml"),
                               ("rId2", "slide", f"../slides/slide{number}.xml"))))
        if slide.get("comments"):
            comment_parts += 1
            items.append((f"rId{len(items) + 1}", "comments", f"../comments/comment{comment_parts}.xml"))
            cms = "".join(f'<p:cm authorId="{a}" dt="2026-12-02T10:4{i}:22.000" idx="{i + 1}"><p:pos x="10" y="10"/>'
                          f"<p:text>{x(t)}</p:text></p:cm>" for i, (a, t) in enumerate(slide["comments"]))
            parts.append((f"ppt/comments/comment{comment_parts}.xml", HEAD + f"<p:cmLst {P_NS}>{cms}</p:cmLst>"))
        show = ' show="0"' if slide.get("hidden") else ""
        parts.append((f"ppt/slides/slide{number}.xml", HEAD + (
            f'<p:sld {P_NS}{show}><p:cSld>{_sptree(shapes)}</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
            "</p:sld>")))
        parts.append((f"ppt/slides/_rels/slide{number}.xml.rels", rels(*items)))
    notes_master = [psp(2, "Header Placeholder 1", None, "hdr"), psp(3, "Slide Image Placeholder 2", None, "sldImg"),
                    psp(4, "Notes Placeholder 3", ["Click to edit Master text styles"], "body", 3)]
    parts.append(("ppt/notesMasters/notesMaster1.xml", HEAD + (
        f'<p:notesMaster {P_NS}><p:cSld>{_sptree(notes_master)}</p:cSld>{CLR_MAP}</p:notesMaster>')))
    parts.append(("ppt/notesMasters/_rels/notesMaster1.xml.rels", rels(("rId1", "theme", "../theme/theme2.xml"))))
    n = len(slides)
    pres_items = [("rId1", "slideMaster", "slideMasters/slideMaster1.xml")]
    pres_items += [(f"rId{i + 1}", "slide", f"slides/slide{i}.xml") for i in range(1, n + 1)]
    pres_items += [(f"rId{n + 2}", "notesMaster", "notesMasters/notesMaster1.xml"),
                   (f"rId{n + 3}", "presProps", "presProps.xml"), (f"rId{n + 4}", "viewProps", "viewProps.xml"),
                   (f"rId{n + 5}", "theme", "theme/theme1.xml"), (f"rId{n + 6}", "tableStyles", "tableStyles.xml")]
    if comment_authors:
        pres_items.append((f"rId{n + 7}", "commentAuthors", "commentAuthors.xml"))
        authors = "".join(f'<p:cmAuthor id="{i}" name="{x(name)}" initials="{x(ini)}" lastIdx="1" clrIdx="{i - 1}"/>'
                          for i, (name, ini) in enumerate(comment_authors, start=1))
        parts.append(("ppt/commentAuthors.xml", HEAD + f"<p:cmAuthorLst {P_NS}>{authors}</p:cmAuthorLst>"))
    if printer:
        pres_items.append((f"rId{n + 8}", "printerSettings", "printerSettings/printerSettings1.bin"))
        parts.append(("ppt/printerSettings/printerSettings1.bin", devmode()))
    slide_ids = "".join(f'<p:sldId id="{255 + i}" r:id="rId{i + 1}"/>' for i in range(1, n + 1))
    presentation = HEAD + (
        f'<p:presentation {P_NS} saveSubsetFonts="1"><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/>'
        f'</p:sldMasterIdLst><p:notesMasterIdLst><p:notesMasterId r:id="rId{n + 2}"/></p:notesMasterIdLst>'
        f'<p:sldIdLst>{slide_ids}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" '
        'cy="9144000"/><p:defaultTextStyle/></p:presentation>')
    root = [("rId1", "officeDocument", "ppt/presentation.xml"), ("rId2", "core", "docProps/core.xml"),
            ("rId3", "app", "docProps/app.xml")]
    if thumbnail:
        root.append(("rId4", "thumbnail", "docProps/thumbnail.jpeg"))
    hidden = sum(1 for s in slides if s.get("hidden"))
    notes_n = sum(1 for s in slides if s.get("notes") is not None)
    app_extra = (f"<Words>{sum(len(s['title'].split()) for s in slides)}</Words><PresentationFormat>Widescreen"
                 f"</PresentationFormat><Paragraphs>{n * 3}</Paragraphs><Slides>{n}</Slides><Notes>{notes_n}</Notes>"
                 f"<HiddenSlides>{hidden}</HiddenSlides><MMClips>0</MMClips>"
                 + titles_of_parts("Slide Titles", [s["title"] for s in slides]))
    out = [("_rels/.rels", rels(*root)), ("ppt/presentation.xml", presentation),
           ("ppt/_rels/presentation.xml.rels", rels(*pres_items))] + parts + [
        ("ppt/theme/theme1.xml", theme_xml()), ("ppt/theme/theme2.xml", theme_xml()),
        ("ppt/presProps.xml", HEAD + f"<p:presentationPr {P_NS}/>"),
        ("ppt/viewProps.xml", HEAD + f'<p:viewPr {P_NS}><p:gridSpacing cx="76200" cy="76200"/></p:viewPr>'),
        ("ppt/tableStyles.xml", HEAD + f'<a:tblStyleLst {A_NS} def="{{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}}"/>'),
        ("docProps/core.xml", core_xml(title, creator, last_by, created, modified)),
        ("docProps/app.xml", app_xml("Microsoft Office PowerPoint", app_extra))]
    if thumbnail:
        out.append(("docProps/thumbnail.jpeg", JPEG))
    return ooxml(out, "presentationml")


# ---------------------------------------------------------------------------------------------------- OpenDocument
ODF_NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
    'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" xmlns:xlink="http://www.w3.org/1999/xlink" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" '
    'xmlns:number="urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0" '
    'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0" '
    'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" '
    'xmlns:chart="urn:oasis:names:tc:opendocument:xmlns:chart:1.0" '
    'xmlns:of="urn:oasis:names:tc:opendocument:xmlns:of:1.2" '
    'xmlns:calcext="urn:org:documentfoundation:names:experimental:calc:xmlns:calcext:1.0" '
    'xmlns:loext="urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0" '
    'xmlns:officeooo="http://openoffice.org/2009/office" '
    'xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0" xmlns:ooo="http://openoffice.org/2004/office" '
    'office:version="1.3"')
MIME = {"odt": "application/vnd.oasis.opendocument.text", "ods": "application/vnd.oasis.opendocument.spreadsheet",
        "odp": "application/vnd.oasis.opendocument.presentation"}
GENERATOR = "LibreOffice/24.8.3.2$Windows_X86_64 LibreOffice_project/0d1c3e5a7b9f2468ace13579bdf02468ace13579"
CONFIG_DIRS = ["Configurations2/accelerator/", "Configurations2/floater/", "Configurations2/images/Bitmaps/",
               "Configurations2/menubar/", "Configurations2/popupmenu/", "Configurations2/progressbar/",
               "Configurations2/statusbar/", "Configurations2/toolbar/", "Configurations2/toolpanel/"]


def op(inner: str, style: str = "Text_20_body") -> str:
    return f'<text:p text:style-name="{style}">{inner}</text:p>'


def ot(text: str, style: str = "Text_20_body") -> str:
    return op(x(text), style)


def oh(level: int, text: str, number: int) -> str:
    mark = f"__RefHeading___Toc{1000 + number}_{2000 + number}"
    return (f'<text:h text:style-name="Heading_20_{level}" text:outline-level="{level}">'
            f'<text:bookmark-start text:name="{mark}"/>{x(text)}<text:bookmark-end text:name="{mark}"/></text:h>')


def otoc(headings: list[tuple[str, int]]) -> str:
    entries = "".join(
        op(f'<text:a xlink:type="simple" xlink:href="#__RefHeading___Toc{1000 + n}_{2000 + n}" '
           f'text:style-name="Index_20_Link" text:visited-style-name="Index_20_Link">{x(t)}<text:tab/>{1 + n // 3}'
           "</text:a>", "Contents_20_1") for n, (t, _) in enumerate(headings, start=1))
    return ('<text:table-of-content text:style-name="Sect1" text:protected="true" text:name="Table of Contents1">'
            '<text:table-of-content-source text:outline-level="10"><text:index-title-template '
            'text:style-name="Contents_20_Heading">Table of Contents</text:index-title-template>'
            '<text:table-of-content-entry-template text:outline-level="1" text:style-name="Contents_20_1">'
            '<text:index-entry-link-start text:style-name="Index_20_Link"/><text:index-entry-chapter/>'
            '<text:index-entry-text/><text:index-entry-tab-stop style:type="right" style:leader-char="."/>'
            '<text:index-entry-page-number/><text:index-entry-link-end/></text:table-of-content-entry-template>'
            '</text:table-of-content-source><text:index-body><text:index-title text:style-name="Sect1" '
            'text:name="Table of Contents1_Head">' + ot("Table of Contents", "Contents_20_Heading")
            + f"</text:index-title>{entries}</text:index-body></text:table-of-content>")


def otable(name: str, rows: list[list]) -> str:
    cells = "".join("<table:table-row>" + "".join(
        f'<table:table-cell table:style-name="{name}.A1" office:value-type="string">{ot(str(c), "Table_20_Contents")}'
        "</table:table-cell>" for c in row) + "</table:table-row>" for row in rows)
    return (f'<table:table table:name="{x(name)}" table:style-name="{x(name)}"><table:table-column '
            f'table:style-name="{x(name)}.A" table:number-columns-repeated="{len(rows[0])}"/>{cells}</table:table>')


def onote(number: int, text: str) -> str:
    return (f'<text:note text:id="ftn{number}" text:note-class="footnote"><text:note-citation>{number}'
            f'</text:note-citation><text:note-body>{ot(text, "Footnote")}</text:note-body></text:note>')


def oannotation(number: int, author: str, text: str) -> str:
    return (f'<office:annotation office:name="__Annotation__{number}"><dc:creator>{x(author)}</dc:creator>'
            f'<dc:date>2026-12-0{1 + number % 8}T14:03:00.000000000</dc:date>{ot(text, "P1")}</office:annotation>')


def oframe_picture(name: str, picture: str, alt: str) -> str:
    return (f'<draw:frame draw:style-name="fr1" draw:name="{name}" text:anchor-type="as-char" svg:width="4cm" '
            f'svg:height="2cm" draw:z-index="0"><draw:image xlink:href="Pictures/{picture}" xlink:type="simple" '
            'xlink:show="embed" xlink:actuate="onLoad" draw:mime-type="image/png"/>'
            f"<svg:title>{x(alt)}</svg:title></draw:frame>")


def oframe_object(ranges: str = "") -> str:
    notify = f' draw:notify-on-update-of-ranges="{ranges}"' if ranges else ""
    return ('<draw:frame draw:style-name="fr2" draw:name="Object1" text:anchor-type="paragraph" svg:width="12cm" '
            f'svg:height="7cm" draw:z-index="1"><draw:object{notify} xlink:href="./Object 1" xlink:type="simple" '
            'xlink:show="embed" xlink:actuate="onLoad"/><draw:image xlink:href="./ObjectReplacements/Object 1" '
            'xlink:type="simple" xlink:show="embed" xlink:actuate="onLoad"/></draw:frame>')


def odf_chart_object(title: str, categories: list[str], series: list[tuple[str, list]]) -> list[tuple[str, str | bytes]]:
    """An embedded LibreOffice chart: its own content (with a local copy of the data), styles and meta, plus the
    replacement picture LibreOffice shows when the object is not loaded."""
    header = "<table:table-row><table:table-cell/>" + "".join(
        f'<table:table-cell office:value-type="string">{ot(name, "P1")}</table:table-cell>' for name, _ in series) \
        + "</table:table-row>"
    rows = "".join(
        f'<table:table-row><table:table-cell office:value-type="string">{ot(c, "P1")}</table:table-cell>' + "".join(
            f'<table:table-cell office:value-type="float" office:value="{s[1][i]}">{ot(str(s[1][i]), "P1")}'
            "</table:table-cell>" for s in series) + "</table:table-row>" for i, c in enumerate(categories))
    content = HEAD + (f'<office:document-content {ODF_NS}><office:body><office:chart><chart:chart '
                      'chart:class="chart:bar" svg:width="12cm" svg:height="7cm"><chart:title>'
                      f'{ot(title, "P1")}</chart:title><chart:plot-area table:cell-range-address="local-table.A1:'
                      f'local-table.{col_letter(len(series) + 1)}{len(categories) + 1}"/><table:table '
                      f'table:name="local-table"><table:table-header-rows>{header}</table:table-header-rows>'
                      f'<table:table-rows>{rows}</table:table-rows></table:table></chart:chart></office:chart>'
                      "</office:body></office:document-content>")
    return [("Object 1/content.xml", content),
            ("Object 1/styles.xml", HEAD + f"<office:document-styles {ODF_NS}><office:styles/></office:document-styles>"),
            ("Object 1/meta.xml", HEAD + f"<office:document-meta {ODF_NS}><office:meta><meta:generator>{GENERATOR}"
             "</meta:generator></office:meta></office:document-meta>"),
            ("ObjectReplacements/Object 1", svm_replacement())]


def odf_meta(title: str, created: str, modified: str, initial_creator: str = "", creator: str = "",
             user_defined: list[tuple[str, str]] = (), stats: str = "") -> str:
    people = (f"<meta:initial-creator>{x(initial_creator)}</meta:initial-creator>" if initial_creator else "") + \
             (f"<dc:creator>{x(creator)}</dc:creator>" if creator else "")
    fields = "".join(f'<meta:user-defined meta:name="{x(n)}" meta:value-type="string">{x(v)}</meta:user-defined>'
                     for n, v in user_defined)
    return HEAD + (f"<office:document-meta {ODF_NS}><office:meta><meta:generator>{GENERATOR}</meta:generator>"
                   f"<dc:title>{x(title)}</dc:title>{people}<meta:creation-date>{created}</meta:creation-date>"
                   f"<dc:date>{modified}</dc:date><meta:editing-cycles>6</meta:editing-cycles>"
                   f"<meta:editing-duration>PT1H12M4S</meta:editing-duration>{stats}{fields}</office:meta>"
                   "</office:document-meta>")


def odf_settings(rng: random.Random) -> str:
    """settings.xml with the printer setup LibreOffice keeps (the driver's data, base64)."""
    blob = base64.b64encode(b"\x9a\x01SGENPRT\x00Level 2 Copier\x00" + bytes(rng.getrandbits(8) for _ in range(48))
                            + b"InputSlot=Auto\nPageSize=A4\nDuplex=None\n").decode()
    item = '<config:config-item config:name="{}" config:type="{}">{}</config:config-item>'
    view = "".join(item.format(n, "long", v) for n, v in (("ViewAreaTop", 0), ("ViewAreaLeft", 0),
                                                         ("ViewAreaWidth", 41528), ("ViewAreaHeight", 19920)))
    conf = (item.format("PrinterName", "string", "Level 2 Copier") + item.format("PrinterSetup", "base64Binary", blob)
            + item.format("PrinterPaperFromSetup", "boolean", "false")
            + item.format("IsKernAsianPunctuation", "boolean", "false"))
    return HEAD + (f'<office:document-settings {ODF_NS}><office:settings><config:config-item-set '
                   f'config:name="ooo:view-settings">{view}</config:config-item-set><config:config-item-set '
                   f'config:name="ooo:configuration-settings">{conf}</config:config-item-set></office:settings>'
                   "</office:document-settings>")


def odf_package(kind: str, content: str, styles: str, meta: str, rng: random.Random, *, pictures: dict = None,
                extra: list[tuple[str, str | bytes]] = (), minimal: bool = False) -> bytes:
    """An OpenDocument package. Not minimal: settings.xml, manifest.rdf, a thumbnail and the Configurations2 folders
    LibreOffice writes; ``extra`` for a chart object or Writer's layout cache."""
    pictures = pictures or {}
    parts: list[tuple[str, str | bytes]] = []
    if not minimal:
        parts += [(d, b"") for d in CONFIG_DIRS]
    parts += [("content.xml", content), ("styles.xml", styles), ("meta.xml", meta)]
    if not minimal:
        parts.append(("settings.xml", odf_settings(rng)))
        parts.append(("manifest.rdf", HEAD + '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                      '<rdf:Description rdf:about="content.xml"><rdf:type rdf:resource="http://docs.oasis-open.org/ns/'
                      'office/1.2/meta/odf#ContentFile"/></rdf:Description></rdf:RDF>'))
        parts.append(("Thumbnails/thumbnail.png", png(16, 22, (250, 250, 250))))
    parts += [(f"Pictures/{name}", data) for name, data in pictures.items()]
    parts += list(extra)
    media = {"xml": "text/xml", "png": "image/png", "rdf": "application/rdf+xml"}
    entries = [f'<manifest:file-entry manifest:full-path="/" manifest:version="1.3" manifest:media-type="{MIME[kind]}"/>']
    for name, _ in parts:
        if name.endswith("/") or name.startswith("Object 1/"):
            continue
        mt = media.get(name.rsplit(".", 1)[-1], "application/binary")
        entries.append(f'<manifest:file-entry manifest:full-path="{x(name)}" manifest:media-type="{mt}"/>')
    if any(name.startswith("Object 1/") for name, _ in parts):
        entries.append('<manifest:file-entry manifest:full-path="Object 1/" manifest:version="1.3" '
                       'manifest:media-type="application/vnd.oasis.opendocument.chart"/>')
    manifest = HEAD + ('<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
                       f'manifest:version="1.3">{"".join(entries)}</manifest:manifest>')
    return package(parts + [("META-INF/manifest.xml", manifest)], MIME[kind].encode())


def odt_styles(header: str = "", footer: str = "") -> str:
    head = f"<style:header>{ot(header, 'Header')}</style:header>" if header else ""
    foot = (f'<style:footer>{op(x(footer) + " " + chr(60) + "text:page-number text:select-page=" + chr(34) + "current"
                                + chr(34) + ">1</text:page-number>", "Footer")}</style:footer>') if footer else ""
    return HEAD + (f"<office:document-styles {ODF_NS}><office:styles><style:default-style style:family=\"paragraph\"/>"
                   '<style:style style:name="Standard" style:family="paragraph" style:class="text"/></office:styles>'
                   '<office:automatic-styles><style:page-layout style:name="pm1"><style:page-layout-properties '
                   'fo:page-width="21.001cm" fo:page-height="29.7cm"/></style:page-layout></office:automatic-styles>'
                   '<office:master-styles><style:master-page style:name="Standard" style:page-layout-name="pm1">'
                   f"{head}{foot}</style:master-page></office:master-styles></office:document-styles>")


def odt_content(blocks: list[str], tracked: list[tuple[str, str, str, str]] = ()) -> str:
    """``tracked``: (id, insertion|deletion, author, deleted text or "")."""
    regions = ""
    if tracked:
        regions = "<text:tracked-changes>" + "".join(
            f'<text:changed-region xml:id="{cid}" text:id="{cid}"><text:{kind}><office:change-info>'
            f"<dc:creator>{x(author)}</dc:creator><dc:date>2026-12-03T11:2{i}:00</dc:date></office:change-info>"
            + (ot(deleted) if kind == "deletion" else "") + f"</text:{kind}></text:changed-region>"
            for i, (cid, kind, author, deleted) in enumerate(tracked)) + "</text:tracked-changes>"
    auto = ('<style:style style:name="fr1" style:family="graphic"/><style:style style:name="Table1" '
            'style:family="table"><style:table-properties style:width="17cm" table:align="margins"/></style:style>')
    return HEAD + (f"<office:document-content {ODF_NS}><office:scripts/><office:font-face-decls/>"
                   f"<office:automatic-styles>{auto}</office:automatic-styles><office:body><office:text>"
                   '<text:sequence-decls><text:sequence-decl text:display-outline-level="0" text:name="Table"/>'
                   f'</text:sequence-decls>{regions}{"".join(blocks)}</office:text></office:body>'
                   "</office:document-content>")


def ods_cell(value, validation: str = "", annotation: str = "") -> str:
    attr = f' table:content-validation-name="{validation}"' if validation else ""
    if value is None or value == "":
        return "<table:table-cell/>"
    if isinstance(value, F):
        return (f'<table:table-cell table:formula="of:={x(value.formula)}" office:value-type="float" '
                f'office:value="{value.cached}" calcext:value-type="float"{attr}>{op(x(value.cached), "P1")}'
                "</table:table-cell>")
    if isinstance(value, (int, float)):
        return (f'<table:table-cell office:value-type="float" office:value="{value}" calcext:value-type="float"{attr}>'
                f'{op(x(value), "P1")}</table:table-cell>')
    return (f'<table:table-cell office:value-type="string" calcext:value-type="string"{attr}>{annotation}'
            f'{op(x(value), "P1")}</table:table-cell>')


def ods_table(sheet: dict) -> str:
    """sheet: name, rows, and optionally hidden (table), hidden_cols, validation (name, column index), cond
    (target range, condition), annotations {(row, col): (author, text)}, chart (ranges)."""
    width = max(len(r) for r in sheet["rows"])
    hidden_cols = set(sheet.get("hidden_cols", ()))
    cols = "".join(f'<table:table-column table:style-name="co1"'
                   f'{" table:visibility=" + chr(34) + "collapse" + chr(34) if c in hidden_cols else ""} '
                   'table:default-cell-style-name="Default"/>' for c in range(1, width + 1))
    shapes = f"<table:shapes>{oframe_object(sheet['chart'])}</table:shapes>" if sheet.get("chart") else ""
    validation = sheet.get("validation")
    notes = sheet.get("annotations", {})
    rows = []
    for r, row in enumerate(sheet["rows"], start=1):
        cells = []
        for c, value in enumerate(row, start=1):
            v_name = validation[0] if validation and c == validation[1] and r > 1 else ""
            note = ""
            if (r, c) in notes:
                author, text = notes[(r, c)]
                note = (f"<office:annotation><dc:creator>{x(author)}</dc:creator><dc:date>2026-12-04T09:15:00"
                        f"</dc:date>{op(x(text), 'P1')}</office:annotation>")
            cells.append(ods_cell(value, v_name, note))
        rows.append(f'<table:table-row table:style-name="ro1">{"".join(cells)}</table:table-row>')
    cond = ""
    if sheet.get("cond"):
        target, condition = sheet["cond"]
        cond = (f'<calcext:conditional-formats><calcext:conditional-format calcext:target-range-address="{target}">'
                f'<calcext:condition calcext:apply-style-name="Bad" calcext:value="{x(condition)}" '
                f'calcext:base-cell-address="{target.split(":")[0]}"/></calcext:conditional-format>'
                "</calcext:conditional-formats>")
    style = "ta2" if sheet.get("hidden") else "ta1"
    return (f'<table:table table:name="{x(sheet["name"])}" table:style-name="{style}">{shapes}{cols}{"".join(rows)}'
            f"{cond}</table:table>")


def ods_content(sheets: list[dict], validations: list[tuple[str, str, str, str]] = (),
                named: list[tuple[str, str, str]] = ()) -> str:
    """``validations``: (name, condition, help title, help text); ``named``: (name, base cell, range)."""
    auto = ('<style:style style:name="co1" style:family="table-column"><style:table-column-properties '
            'style:column-width="3.5cm"/></style:style><style:style style:name="ro1" style:family="table-row">'
            '<style:table-row-properties style:row-height="0.452cm"/></style:style><style:style style:name="ta1" '
            'style:family="table" style:master-page-name="Default"><style:table-properties table:display="true" '
            'style:writing-mode="lr-tb"/></style:style><style:style style:name="ta2" style:family="table" '
            'style:master-page-name="Default"><style:table-properties table:display="false" '
            'style:writing-mode="lr-tb"/></style:style>')
    vals = ""
    if validations:
        vals = "<table:content-validations>" + "".join(
            f'<table:content-validation table:name="{n}" table:condition="{x(cond)}" table:allow-empty-cell="true" '
            f'table:base-cell-address="{x(sheets[0]["name"])}.A2"><table:help-message table:title="{x(t)}" '
            f'table:display="true">{op(x(h), "P1")}</table:help-message></table:content-validation>'
            for n, cond, t, h in validations) + "</table:content-validations>"
    names = ""
    if named:
        names = "<table:named-expressions>" + "".join(
            f'<table:named-range table:name="{x(n)}" table:base-cell-address="{x(b)}" '
            f'table:cell-range-address="{x(rng_)}"/>' for n, b, rng_ in named) + "</table:named-expressions>"
    tables = "".join(ods_table(s) for s in sheets)
    return HEAD + (f"<office:document-content {ODF_NS}><office:scripts/><office:font-face-decls/>"
                   f"<office:automatic-styles>{auto}</office:automatic-styles><office:body><office:spreadsheet>"
                   f'<table:calculation-settings table:automatic-find-labels="false"/>{vals}{tables}{names}'
                   "</office:spreadsheet></office:body></office:document-content>")


ODS_STYLES = HEAD + (f"<office:document-styles {ODF_NS}><office:styles><style:default-style "
                     'style:family="table-cell"/></office:styles><office:master-styles><style:master-page '
                     'style:name="Default" style:page-layout-name="Mpm1"><style:header>'
                     + op("<text:sheet-name>???</text:sheet-name>", "P1")
                     + "</style:header><style:footer>"
                     + op('Page <text:page-number text:select-page="current">1</text:page-number>', "P1")
                     + "</style:footer></style:master-page></office:master-styles></office:document-styles>")


def odp_frame(cls: str, paras: list[str], y: float) -> str:
    if cls == "outline":
        body = "<text:list>" + "".join(f"<text:list-item>{ot(t, 'P1')}</text:list-item>" for t in paras) + "</text:list>"
    else:
        body = "".join(ot(t, "P1") for t in paras)
    return (f'<draw:frame presentation:style-name="pr1" draw:layer="layout" svg:width="25cm" svg:height="3cm" '
            f'svg:x="1.5cm" svg:y="{y}cm" presentation:class="{cls}"><draw:text-box>{body}</draw:text-box></draw:frame>')


def odp_group(name: str, texts: list[str]) -> str:
    shapes = "".join(
        f'<draw:custom-shape draw:style-name="gr2" draw:layer="layout" svg:width="5cm" svg:height="2cm" '
        f'svg:x="{2 + 6 * i}cm" svg:y="9cm">{ot(t, "P1")}<draw:enhanced-geometry svg:viewBox="0 0 21600 21600" '
        'draw:type="rectangle" draw:enhanced-path="M 0 0 L 21600 0 21600 21600 0 21600 0 0 Z N"/>'
        "</draw:custom-shape>" for i, t in enumerate(texts))
    return f'<draw:g draw:name="{x(name)}">{shapes}</draw:g>'


def odp_table(rows: list[list]) -> str:
    cells = "".join("<table:table-row>" + "".join(
        f"<table:table-cell>{ot(str(c), 'P1')}</table:table-cell>" for c in row) + "</table:table-row>" for row in rows)
    return ('<draw:frame draw:style-name="standard" draw:layer="layout" svg:width="20cm" svg:height="4cm" '
            f'svg:x="2cm" svg:y="5cm"><table:table table:template-name="default"><table:table-column '
            f'table:number-columns-repeated="{len(rows[0])}"/>{cells}</table:table></draw:frame>')


def odp_content(pages: list[dict]) -> str:
    """Each page: title, and optionally bullets, group (name, texts), table rows, notes [texts], comment (author, text)."""
    out = []
    for n, page in enumerate(pages, start=1):
        frames = [odp_frame("title", [page["title"]], 1)]
        if page.get("bullets"):
            frames.append(odp_frame("outline", page["bullets"], 4.5))
        if page.get("group"):
            frames.append(odp_group(*page["group"]))
        if page.get("table"):
            frames.append(odp_table(page["table"]))
        if page.get("comment"):
            author, text = page["comment"]
            frames.append(f'<officeooo:annotation svg:x="20cm" svg:y="1cm" svg:width="0.6cm" svg:height="0.6cm">'
                          f"<dc:creator>{x(author)}</dc:creator><dc:date>2026-12-05T13:30:00.000000000</dc:date>"
                          f"{ot(text, 'P1')}</officeooo:annotation>")
        notes = ""
        if page.get("notes") is not None:
            notes = (f'<presentation:notes draw:style-name="dp2"><draw:page-thumbnail draw:style-name="gr1" '
                     f'draw:layer="layout" svg:width="14cm" svg:height="10cm" svg:x="3cm" svg:y="2cm" '
                     f'draw:page-number="{n}" presentation:class="page"/><draw:frame presentation:style-name="pr2" '
                     'draw:layer="layout" svg:width="16cm" svg:height="12cm" svg:x="2cm" svg:y="14cm" '
                     f'presentation:class="notes" presentation:placeholder="false"><draw:text-box>'
                     f'{"".join(ot(t, "P1") for t in page["notes"])}</draw:text-box></draw:frame></presentation:notes>')
        out.append(f'<draw:page draw:name="page{n}" draw:style-name="dp1" draw:master-page-name="Default" '
                   f'presentation:presentation-page-layout-name="AL1T0">{"".join(frames)}{notes}</draw:page>')
    return HEAD + (f"<office:document-content {ODF_NS}><office:scripts/><office:automatic-styles>"
                   '<style:style style:name="dp1" style:family="drawing-page"/></office:automatic-styles><office:body>'
                   f'<office:presentation>{"".join(out)}<presentation:settings presentation:mouse-visible="false"/>'
                   "</office:presentation></office:body></office:document-content>")


def odp_styles(logo: str | None) -> str:
    """The slide master (master page) with its placeholders, footer text and optionally a logo picture."""
    picture = ""
    if logo:
        picture = ('<draw:frame draw:style-name="gr3" draw:layer="backgroundobjects" svg:width="3cm" svg:height="1.5cm" '
                   f'svg:x="24cm" svg:y="17cm"><draw:image xlink:href="Pictures/{logo}" xlink:type="simple" '
                   'xlink:show="embed" xlink:actuate="onLoad" draw:mime-type="image/png"/><svg:title>Institute logo'
                   "</svg:title></draw:frame>")
    return HEAD + (f"<office:document-styles {ODF_NS}><office:styles/><office:master-styles><style:master-page "
                   'style:name="Default" style:page-layout-name="PM1" draw:style-name="Mdp1">'
                   + odp_frame("title", ["Click to add Title"], 1) + odp_frame("outline", ["Click to add Text"], 4.5)
                   + '<draw:frame presentation:style-name="Default-footer" draw:layer="backgroundobjects" '
                   'svg:width="8cm" svg:height="1cm" svg:x="10cm" svg:y="18cm" presentation:class="footer">'
                   f'<draw:text-box>{ot(ORG, "P1")}</draw:text-box></draw:frame>{picture}<presentation:notes '
                   'style:page-layout-name="PM2"><draw:page-thumbnail presentation:class="page"/></presentation:notes>'
                   "</style:master-page></office:master-styles></office:document-styles>")


# ------------------------------------------------------------------------------------------------- the 24 files
CREATED, MODIFIED = "2026-11-24T09:12:00Z", "2026-12-04T15:40:00Z"
ODF_CREATED, ODF_MODIFIED = "2026-11-24T09:12:31.480000000", "2026-12-04T15:40:09.112000000"
EQUIPMENT = ["Bench grinder", "Drill press", "Welding screen", "Fume extractor", "Projector", "Laptop trolley",
             "Pallet jack", "Spray booth filter", "First aid kit", "Fire blanket", "Oscilloscope", "Soldering station"]
ROOMS = ["K1.04", "K1.07", "K2.11", "R3.02", "R3.05", "Workshop B", "Library annex"]
CONDITION = ["Serviceable", "Repair", "Retired", "Awaiting parts"]
COST_CENTRES = ["Facilities", "Library", "Trades", "Health", "IT services", "Student services"]


def _equipment_rows(rng: random.Random, count: int) -> list[list]:
    rows = []
    for i in range(count):
        rows.append([f"MP-{4100 + i:05d}", rng.choice(EQUIPMENT), rng.choice(ROOMS), rng.choice(CONDITION),
                     f"{rng.randint(1, 28):02d}/{rng.randint(1, 12):02d}/2027", rng.randint(80, 4200)])
    return rows


def d1_equipment_audit(rng) -> TestFile:
    heads = [("Scope", "_Toc2101"), ("Method", "_Toc2102"), ("Findings", "_Toc2103"), ("Recommendations", "_Toc2104")]
    rows = [["Asset tag", "Item", "Location", "Condition", "Next service"]] + [r[:5] for r in _equipment_rows(rng, 10)]
    body = [wp("Campus equipment audit 2026", "Title"), wtoc([(t, b, i + 2) for i, (t, b) in enumerate(heads)]),
            wheading(1, "Scope", "_Toc2101", 1),
            wpara(wr("The audit covered every tagged item at the Kelvin Downs and Riverbend campuses"), wfootref(1),
                  wr(".")),
            wheading(1, "Method", "_Toc2102", 2),
            wpara(wcomment(0, wr("Items were sighted, tested and tagged by the facilities team.")),
                  wr(" Test results are kept in the asset system.")),
            wpara(wpicture("Institute logo")),
            wheading(1, "Findings", "_Toc2103", 3), wtable(rows),
            wpara(wr("Eleven items were overdue for testing"), wfootref(2), wr(".")),
            wheading(1, "Recommendations", "_Toc2104", 4),
            wp("Book the overdue items for testing before the end of term 1, 2027.", "ListParagraph")]
    data = make_docx(rng, title="Campus equipment audit 2026", creator="Facilities Office", last_by="Facilities Office",
                     created=CREATED, modified=MODIFIED, body=body, header=[wp(f"{ORG} | Facilities", "Header")],
                     footer=[wp("OFFICIAL | Page ", "Footer")],
                     footnotes=["Test and tag under the institute's electrical safety procedure.",
                                "Overdue means more than 12 months since the last test."],
                     comments=[("Facilities Reviewer", "FR", "Add the count of items sighted.")], picture=True,
                     sharepoint="<ContentTypeId>0x0101007A1B2C</ContentTypeId><DocumentStatus>Final</DocumentStatus>"
                                "<Campus>Kelvin Downs</Campus>")
    return TestFile("d1-equipment-audit.docx", "docx", True, "Campus equipment audit 2026",
                    ["headings", "TOC field", "table", "header and footer", "footnotes", "comment (role author)",
                     "picture (logo)", "SharePoint custom XML"],
                    ["commentsExtended/commentsIds/people parts", "settings rsids", "customXml item"], data=data)


def d2_network_status(rng) -> TestFile:
    weeks = ["Wk 44", "Wk 45", "Wk 46", "Wk 47", "Wk 48"]
    rows = [["Milestone", "Due", "Status"], ["Core switch replaced", "15/11/2026", "Done"],
            ["Wireless survey", "29/11/2026", "Done"], ["Library access points", "13/12/2026", "In progress"],
            ["Workshop cabling", "31/01/2027", "Not started"]]
    body = [wheading(1, "Network upgrade project: status at week 48"),
            wp("The project is on budget. Two milestones are complete; one is in progress."),
            wtable(rows),
            wpara(wr("The cut-over for the library was moved "), wdel(21, "Project Office", "2026-12-02T09:00:00Z",
                  "to week 49"), wins(22, "Project Office", "2026-12-02T09:00:00Z", "to week 50"), wr("."),
                  wfootref(1, "endnote")),
            wpara(wchart()),
            wp("Next report: week 50.")]
    data = make_docx(rng, title="Network upgrade project status", creator="Project Office", last_by="Project Office",
                     created=CREATED, modified=MODIFIED, body=body, header=[wp("Network upgrade project", "Header")],
                     footer=[wp("OFFICIAL | Page ", "Footer")],
                     endnotes=["Moved to avoid the end-of-year assessment period."],
                     chart=("Access points installed", weeks, [("Installed", [4, 9, 15, 22, 27]),
                                                               ("Planned", [5, 10, 15, 20, 25])]))
    return TestFile("d2-network-status.docx", "docx", True, "Network upgrade project status",
                    ["heading", "table", "tracked changes (role author)", "endnote", "chart", "header and footer"],
                    ["chart style and colour parts", "embedded workbook with the chart data"], data=data)


def d3_room_timetable(rng) -> TestFile:
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
    rows = [["Room", "Day", "Start", "End", "Unit code"]]
    for _ in range(14):
        hour = rng.randint(8, 15)
        rows.append([rng.choice(ROOMS), rng.choice(days), f"{hour:02d}:00", f"{hour + 2:02d}:00",
                     f"UEE{rng.randint(10000, 99999)}"])
    body = [wheading(1, "Room timetable, semester 1 2027"),
            wp("Bookings are confirmed for teaching rooms only. Changes go through the timetabling inbox."),
            wtable(rows), wp("Version 3, issued 04/12/2026.")]
    data = make_docx(rng, title="Room timetable semester 1 2027", creator="Timetabling", last_by="Timetabling",
                     created=CREATED, modified=MODIFIED, body=body, header=[wp("Timetabling", "Header")],
                     footer=[wp("Page ", "Footer")], minimal=True)
    return TestFile("d3-room-timetable.docx", "docx", True, "Room timetable semester 1 2027",
                    ["heading", "table", "header and footer", "minimal part set (as a library writes)"], data=data)


def d4_incident_followup(rng) -> TestFile:
    planted = [Planted("Jarrah Wickersham-Lowe", "body paragraph"), Planted("S7700451", "body paragraph"),
               Planted("0491 570 156", "table cell"), Planted("Priya Anstruther-Vale", "footer; document creator"),
               Planted("p.anstruther-vale@example.org", "footer"),
               Planted("Tamsin Halloway-Reyes", "comment author only"),
               Planted("Bartholomew Quince", "tracked change author; last modified by"),
               Planted("14/03/2006", "tracked deletion"),
               Planted("27 Quandong Street, Lake Tyrrell North VIC 3594", "footnote")]
    body = [wheading(1, "Incident follow-up report"),
            wpara(wr("Learner Jarrah Wickersham-Lowe (student number S7700451) was involved in a minor incident in "
                     "Workshop B on 26/11/2026"), wfootref(1), wr(".")),
            wtable([["Contact", "Number", "Called"], ["Learner mobile", "0491 570 156", "27/11/2026"],
                    ["Campus security", "Extension 4410", "26/11/2026"]]),
            wpara(wcomment(0, wr("A first aid officer attended and no further treatment was needed.")),
                  wr(" Records were updated")),
            wpara(wr("Identity was confirmed against the enrolment record"),
                  wdel(31, "Bartholomew Quince", "2026-11-28T08:30:00Z", " (date of birth 14/03/2006)"),
                  wins(32, "Bartholomew Quince", "2026-11-28T08:30:00Z", " by the student services team"), wr(".")),
            wpara(wpicture("Institute logo"))]
    data = make_docx(rng, title="Incident follow-up report", creator="Priya Anstruther-Vale",
                     last_by="Bartholomew Quince", created=CREATED, modified=MODIFIED, body=body,
                     header=[wp(f"{ORG} | Student services", "Header")],
                     footer=[wp("Prepared by Priya Anstruther-Vale, p.anstruther-vale@example.org | Page ", "Footer")],
                     footnotes=["Home address on file: 27 Quandong Street, Lake Tyrrell North VIC 3594."],
                     comments=[("Tamsin Halloway-Reyes", "TH", "Please attach the first aid register entry.")],
                     picture=True)
    return TestFile("d4-incident-followup.docx", "docx", False, "Incident follow-up report",
                    ["heading", "table", "footnote", "comment", "tracked insertion and deletion", "picture",
                     "header and footer"], ["commentsExtended/commentsIds/people parts", "settings rsids"],
                    planted, data)


def d5_placement_letter(rng) -> TestFile:
    planted = [Planted("Delphine Okonkwo-Marsh", "header"), Planted("Callum Featherstonhaugh", "body address block"),
               Planted("9 Bilby Lane, Mallee Bend VIC 3598", "body address block"),
               Planted("Ingrid Sørbø-Nakamura", "custom document property"),
               Planted("Rangi Thornbury-Ellis", "SharePoint people field (custom XML)"),
               Planted("rangi.thornbury-ellis@example.org", "SharePoint people field (custom XML)"),
               Planted("Hamish Yeoh-Barrington", "chart series name (chart cache)")]
    body = [wp("Mr Callum Featherstonhaugh"), wp("9 Bilby Lane, Mallee Bend VIC 3598"),
            wheading(1, "Work placement: confirmation of supervisor"),
            wp("Thank you for hosting a learner from the Certificate III in Electrotechnology. Your supervisor is "
               "listed in the header of this letter."),
            wp("Placement hours so far, by supervisor:"), wpara(wchart()),
            wp("Please call the placement office if anything changes.")]
    data = make_docx(rng, title="Work placement supervisor letter", creator="Placement Office",
                     last_by="Placement Office", created=CREATED, modified=MODIFIED, body=body,
                     header=[wp("Ref: WPL-2026-118 | Supervisor: Delphine Okonkwo-Marsh", "Header")],
                     footer=[wp("OFFICIAL | Page ", "Footer")],
                     custom=[("Case officer", "Ingrid Sørbø-Nakamura"), ("Reference", "WPL-2026-118")],
                     sharepoint=("<CaseOwner><UserInfo><DisplayName>Rangi Thornbury-Ellis</DisplayName>"
                                 "<AccountId>12</AccountId><AccountType/></UserInfo></CaseOwner>"
                                 "<CaseOwnerEmail>rangi.thornbury-ellis@example.org</CaseOwnerEmail>"),
                     chart=("Placement hours", ["October", "November"],
                            [("Hamish Yeoh-Barrington", [38, 76]), ("Workshop roster", [20, 40])]))
    return TestFile("d5-placement-letter.docx", "docx", False, "Work placement supervisor letter",
                    ["address block", "header and footer", "custom property", "SharePoint custom XML", "chart"],
                    ["customXml item", "chart style and colour parts", "embedded workbook with the chart data"],
                    planted, data)


def x1_equipment_register(rng) -> TestFile:
    rows = [["Asset tag", "Item", "Location", "Condition", "Next service", "Value"]] + _equipment_rows(rng, 20)
    lookups = [["Condition"]] + [[c] for c in CONDITION]
    summary = [["Condition", "Items", "Value"]] + [
        [c, F(f'COUNTIF(Register!D:D,"{c}")', sum(1 for r in rows[1:] if r[3] == c)),
         F(f'SUMIF(Register!D:D,"{c}",Register!F:F)', sum(r[5] for r in rows[1:] if r[3] == c))] for c in CONDITION]
    summary.append(["Total", F("SUM(B2:B5)", 20), F("SUM(C2:C5)", sum(r[5] for r in rows[1:]))])
    sheets = [{"name": "Register", "rows": rows, "table": ("Table1", "EquipmentTable"), "printer": True,
               "cond": [("E2:E21", "DATEVALUE(E2)<TODAY()+30")],
               "validations": [{"sqref": "D2:D200", "formula": "ConditionList", "title": "Condition",
                                "prompt": "Choose a condition from the list"}],
               "header_footer": ("&LEquipment register&R&D", "&CPage &P of &N")},
              {"name": "Lookups", "rows": lookups, "state": "hidden"},
              {"name": "Summary", "rows": summary}]
    data = make_xlsx(title="Equipment register 2026", creator="Facilities Office", last_by="Facilities Office",
                     created=CREATED, modified=MODIFIED, sheets=sheets, thumbnail_wmf=True,
                     defined=[("_xlnm._FilterDatabase", "Register!$A$1:$F$21", True, 0),
                              ("_xlnm.Print_Area", "Register!$A$1:$F$21", False, 0),
                              ("ConditionList", "Lookups!$A$2:$A$5", False, None)])
    return TestFile("x1-equipment-register.xlsx", "xlsx", True, "Equipment register 2026",
                    ["three sheets", "hidden sheet", "table", "formulas", "pivot-like summary (COUNTIF/SUMIF)",
                     "defined names", "conditional format", "data validation", "header and footer"],
                    ["printerSettings1.bin", "docProps/thumbnail.wmf (preview picture)", "calcChain"], data=data)


def x2_budget(rng) -> TestFile:
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]
    rows = [["Cost centre"] + months + ["Total"]]
    for r, centre in enumerate(COST_CENTRES, start=2):
        values = [rng.randint(8, 60) * 1000 for _ in months]
        rows.append([centre] + values + [F(f"SUM(B{r}:G{r})", sum(values))])
    totals = ["Total"] + [F(f"SUM({col_letter(c)}2:{col_letter(c)}7)", sum(rows[r][c - 1] for r in range(1, 7)))
                          for c in range(2, 8)]
    rows.append(totals + [F("SUM(H2:H7)", sum(v.cached for v in totals[1:]))])
    records = [(centre, month, rows[i + 1][j + 1]) for i, centre in enumerate(COST_CENTRES)
               for j, month in enumerate(months)]
    pivot = {"source_sheet": "Data", "source_ref": "A1:C37", "fields": [("Cost centre", COST_CENTRES),
                                                                       ("Month", months), ("Amount", None)],
             "records": records, "row_field": 0, "data_field": 2, "data_name": "Sum of Amount",
             "location": "A3:B10", "refreshed_by": "Finance Office"}
    data_rows = [["Cost centre", "Month", "Amount"]] + [list(r) for r in records]
    pivot_rows = [[], [], ["Row Labels", "Sum of Amount"]] + [
        [c, sum(a for cc, _, a in records if cc == c)] for c in COST_CENTRES] + [
        ["Grand Total", sum(a for _, _, a in records)]]
    sheets = [{"name": "Budget", "rows": rows, "chart": ("Budget by cost centre", COST_CENTRES,
                                                         [("Jan", [r[1] for r in rows[1:7]]),
                                                          ("Feb", [r[2] for r in rows[1:7]])])},
              {"name": "Pivot", "rows": pivot_rows, "pivot": True},
              {"name": "Data", "rows": data_rows, "autofilter": True},
              {"name": "Calc", "rows": [["GST rate", 0.1], ["Indexation", 0.035]], "state": "veryHidden"}]
    data = make_xlsx(title="Operating budget 2027", creator="Finance Office", last_by="Finance Office",
                     created=CREATED, modified=MODIFIED, sheets=sheets, pivot=pivot,
                     defined=[("GST_Rate", "Calc!$B$1", False, None), ("Indexation", "Calc!$B$2", False, None)])
    return TestFile("x2-budget.xlsx", "xlsx", True, "Operating budget 2027",
                    ["four sheets", "very hidden sheet", "formulas", "defined names", "pivot table and cache",
                     "chart", "autofilter"], ["chart style and colour parts", "calcChain"], data=data)


def x3_bus_timetable(rng) -> TestFile:
    def times(start: int, count: int) -> list[list]:
        return [[f"Route {r}", f"{(start + i * 25) // 60:02d}:{(start + i * 25) % 60:02d}", stop]
                for i, (r, stop) in enumerate((rng.choice((12, 14, 31)), rng.choice(("Kelvin Downs", "Riverbend",
                                                                                       "Station")))
                                              for _ in range(count))]
    sheets = [{"name": "Weekday", "rows": [["Route", "Departs", "Stop"]] + times(420, 18)},
              {"name": "Weekend", "rows": [["Route", "Departs", "Stop"]] + times(540, 8)}]
    data = make_xlsx(title="Campus shuttle timetable", creator="Transport", last_by="Transport", created=CREATED,
                     modified=MODIFIED, sheets=sheets, minimal=True)
    return TestFile("x3-bus-timetable.xlsx", "xlsx", True, "Campus shuttle timetable",
                    ["two sheets", "minimal part set (as a library writes)"], data=data)


def x4_support_register(rng) -> TestFile:
    planted = [Planted("Ellery Marchetti-Owusu", "register row"), Planted("S7700812", "register row"),
               Planted("0491 570 157", "register row"), Planted("e.marchetti-owusu@example.org", "register row"),
               Planted("Petra Lindgren-Abiodun", "register row; pivot cache"),
               Planted("Wilhelmina Strachan-Oduya", "hidden sheet only"),
               Planted("03 5550 4821", "hidden sheet only"),
               Planted("Aurelio Battersby-Nguyen", "cell comment author (and Excel's bold author prefix)")]
    rows = [["Name", "Student number", "Mobile", "Email", "Support type", "Follow-up"],
            ["Ellery Marchetti-Owusu", "S7700812", "0491 570 157", "e.marchetti-owusu@example.org", "Study skills",
             "11/12/2026"],
            ["Petra Lindgren-Abiodun", "S7700934", "0491 571 266", "p.lindgren-abiodun@example.org", "Financial",
             "15/12/2026"]]
    support = ["Study skills", "Financial"]
    pivot = {"source_sheet": "Register", "source_ref": "A1:F3",
             "fields": [("Name", [rows[1][0], rows[2][0]]), ("Support type", support), ("Count", None)],
             "records": [(rows[1][0], "Study skills", 1), (rows[2][0], "Financial", 1)], "row_field": 1,
             "data_field": 2, "data_name": "Count of Name", "location": "A3:B6", "refreshed_by": "Student Services"}
    sheets = [{"name": "Register", "rows": rows, "printer": True, "autofilter": True,
               "validations": [{"sqref": "E2:E200", "formula": '"Study skills,Financial,Wellbeing,Accessibility"',
                                "title": "Support type", "prompt": "Pick the main type of support"}],
               "comments": [("E2", "Aurelio Battersby-Nguyen", "Checked with the campus counsellor.")]},
              {"name": "Contacts", "state": "hidden",
               "rows": [["Learner", "Emergency contact", "Phone"],
                        ["Ellery Marchetti-Owusu", "Wilhelmina Strachan-Oduya", "03 5550 4821"]]},
              {"name": "Summary", "rows": [[], [], ["Support type", "Count of Name"], ["Study skills", 1],
                                           ["Financial", 1], ["Grand Total", 2]], "pivot": True}]
    data = make_xlsx(title="Student support register", creator="Student Services", last_by="Student Services",
                     created=CREATED, modified=MODIFIED, sheets=sheets, pivot=pivot)
    return TestFile("x4-support-register.xlsx", "xlsx", False, "Student support register",
                    ["register sheet", "hidden sheet", "cell comment", "data validation", "pivot table and cache"],
                    ["printerSettings1.bin", "legacy VML comment drawing"], planted, data)


def x5_casual_hours(rng) -> TestFile:
    staff = ["Odalys Fairweather-Kim", "Tobias Ashgrove-Mensah", "Saoirse Delacroix-Watt"]
    planted = [Planted(name, "pivot cache only (source sheet deleted)") for name in staff]
    planted += [Planted("Cornelius Babbage-Tran", "pivot cache refreshedBy attribute; last modified by"),
                Planted("Leopold Grisewood-Abara", "chart series name only (chart cache)")]
    departments = ["Trades", "Library", "Health"]
    records = [(staff[i % 3], departments[i % 3], round(rng.uniform(3, 9) * 2) / 2) for i in range(9)]
    pivot = {"source_sheet": "Timesheets", "source_ref": "A1:C10",
             "fields": [("Staff member", staff), ("Department", departments), ("Hours", None)],
             "records": records, "row_field": 1, "data_field": 2, "data_name": "Sum of Hours", "location": "A3:B7",
             "refreshed_by": "Cornelius Babbage-Tran"}
    by_dept = {d: sum(h for _, dd, h in records if dd == d) for d in departments}
    summary = [["Casual hours, fortnight ending 04/12/2026"], [], ["Department", "Sum of Hours"]] + [
        [d, by_dept[d]] for d in departments] + [["Grand Total", sum(by_dept.values())]]
    sheets = [{"name": "Summary", "rows": summary, "pivot": True, "printer": True,
               "chart": ("Hours by department", departments,
                         [("Leopold Grisewood-Abara", [6, 4.5, 3]), ("Team total", list(by_dept.values()))])}]
    data = make_xlsx(title="Casual hours summary", creator="Payroll Office", last_by="Cornelius Babbage-Tran",
                     created=CREATED, modified=MODIFIED, sheets=sheets, pivot=pivot)
    return TestFile("x5-casual-hours.xlsx", "xlsx", False, "Casual hours summary",
                    ["summary sheet", "pivot table whose source sheet was deleted (cache keeps the rows)", "chart"],
                    ["printerSettings1.bin", "chart style and colour parts"], planted, data)


def p1_safety_induction(rng) -> TestFile:
    slides = [{"layout": 0, "title": "Workshop safety induction", "notes": ["Welcome everyone and check the sign-in."]},
              {"layout": 1, "title": "Before you start", "bullets": ["Wear the PPE listed for the area",
                                                                     "Check the machine guard", "Know the exits"],
               "notes": ["Point out the PPE station by the door."]},
              {"layout": 2, "title": "Lock out, tag out", "group": ("Isolation steps", ["Inspect", "Isolate",
                                                                                        "Tag out", "Test"]),
               "notes": ["Walk through each step with the practice lock."]},
              {"layout": 2, "title": "PPE by area", "table": [["Area", "Eyes", "Ears", "Feet"],
                                                              ["Welding bay", "Shield", "Plugs", "Steel cap"],
                                                              ["Machine shop", "Glasses", "Muffs", "Steel cap"]],
               "notes": ["Glasses are issued at the store."]}]
    data = make_pptx(title="Workshop safety induction", creator="Trades Faculty", last_by="Trades Faculty",
                     created=CREATED, modified=MODIFIED, slides=slides, master_logo=True)
    return TestFile("p1-safety-induction.pptx", "pptx", True, "Workshop safety induction",
                    ["slide master with logo", "three layouts", "grouped shapes", "table", "speaker notes"],
                    ["docProps/thumbnail.jpeg"], data=data)


def p2_enrolments(rng) -> TestFile:
    quarters = ["Q1", "Q2", "Q3"]
    slides = [{"layout": 0, "title": "Enrolment figures, quarter 3", "notes": ["Figures are from the census date."]},
              {"layout": 2, "title": "Enrolments by quarter",
               "chart": ("Enrolments", quarters, [("Trades", [412, 398, 431]), ("Health", [288, 301, 296])]),
               "notes": ["Trades is up 8 per cent on quarter 2."]},
              {"layout": 1, "title": "What is next", "bullets": ["Census for quarter 4 on 02/02/2027",
                                                                 "New short courses from term 1"], "notes": []}]
    data = make_pptx(title="Enrolment figures Q3", creator="Planning Office", last_by="Planning Office",
                     created=CREATED, modified=MODIFIED, slides=slides, printer=True)
    return TestFile("p2-enrolments.pptx", "pptx", True, "Enrolment figures Q3",
                    ["slide master", "chart", "speaker notes", "bullets"],
                    ["chart style and colour parts", "embedded workbook with the chart data", "printerSettings1.bin",
                     "docProps/thumbnail.jpeg"], data=data)


def p3_team_update(rng) -> TestFile:
    planted = [Planted("Ngaire Brightwater-Lisle", "slide body"), Planted("0491 570 158", "grouped shape"),
               Planted("Kiri Villanueva-Ross", "speaker notes only"),
               Planted("k.villanueva-ross@example.org", "speaker notes only"),
               Planted("Ottilie Marchbanks", "comment author only")]
    slides = [{"layout": 0, "title": "Team update, week 48", "notes": ["Keep this to ten minutes."]},
              {"layout": 1, "title": "Welcome", "bullets": ["Welcome to Ngaire Brightwater-Lisle, our new trainer",
                                                            "Induction runs all next week"],
               "notes": ["Kiri Villanueva-Ross is the buddy for the first month; reach Kiri at "
                         "k.villanueva-ross@example.org."], "comments": [(1, "Check the start date with HR.")]},
              {"layout": 2, "title": "On call this week", "group": ("On call", ["After hours line", "0491 570 158"]),
               "notes": []}]
    data = make_pptx(title="Team update week 48", creator="Trades Faculty", last_by="Trades Faculty",
                     created=CREATED, modified=MODIFIED, slides=slides,
                     comment_authors=[("Ottilie Marchbanks", "OM")])
    return TestFile("p3-team-update.pptx", "pptx", False, "Team update week 48",
                    ["slide master", "bullets", "grouped shapes", "speaker notes", "comment"],
                    ["docProps/thumbnail.jpeg"], planted, data)


def p4_case_conference(rng) -> TestFile:
    planted = [Planted("Esperanza Whitlock-Danjuma", "table cell"), Planted("09/08/2005", "table cell"),
               Planted("41 Saltbush Road, Ouyen East VIC 3490", "hidden slide"),
               Planted("Lucian Abernethy-Kaur", "picture alt text"), Planted("0491 570 159", "speaker notes"),
               Planted("Margarethe Iwu-Sinclair", "document creator")]
    slides = [{"layout": 0, "title": "Case conference 03/12/2026", "notes": []},
              {"layout": 2, "title": "Learner", "table": [["Name", "Date of birth", "Program"],
                                                          ["Esperanza Whitlock-Danjuma", "09/08/2005",
                                                           "Certificate II in Hospitality"]],
               "notes": ["Guardian prefers a call on 0491 570 159 after 3 pm."]},
              {"layout": 1, "title": "Housing", "bullets": ["Current address: 41 Saltbush Road, Ouyen East VIC 3490"],
               "hidden": True, "notes": []},
              {"layout": 2, "title": "Orientation", "picture": "Photo of Lucian Abernethy-Kaur at orientation",
               "notes": []}]
    data = make_pptx(title="Case conference", creator="Margarethe Iwu-Sinclair", last_by="Student Services",
                     created=CREATED, modified=MODIFIED, slides=slides)
    return TestFile("p4-case-conference.pptx", "pptx", False, "Case conference",
                    ["table", "hidden slide", "picture with alt text", "speaker notes"],
                    ["docProps/thumbnail.jpeg"], planted, data)


def o1_library_hours(rng) -> TestFile:
    heads = [("Opening hours", 1), ("Holiday closures", 1), ("Contact", 1)]
    blocks = [ot("Library opening hours 2027", "Title"), otoc(heads), oh(1, "Opening hours", 1),
              otable("Table1", [["Campus", "Weekdays", "Saturday"], ["Kelvin Downs", "08:00 to 20:00", "10:00 to 14:00"],
                                ["Riverbend", "08:30 to 17:00", "Closed"]]),
              oh(1, "Holiday closures", 2),
              op("The library closes between Christmas and New Year" + onote(1, "Online services stay open.") + "."),
              oh(1, "Contact", 3), ot("Ask at the loans desk or use the library chat on the student portal.")]
    content = odt_content(blocks)
    data = odf_package("odt", content, odt_styles("Library services", "OFFICIAL | Page"),
                       odf_meta("Library opening hours", ODF_CREATED, ODF_MODIFIED), rng,
                       extra=[("layout-cache", layout_cache())])
    return TestFile("o1-library-hours.odt", "odt", True, "Library opening hours",
                    ["headings", "table of contents", "table", "footnote", "header and footer"],
                    ["layout-cache", "settings.xml with printer setup", "Configurations2 folders", "thumbnail",
                     "manifest.rdf"], data=data)


def o2_fleet_servicing(rng) -> TestFile:
    rows = [["Vehicle", "Odometer", "Next service"]] + [
        [f"Fleet {n}", f"{rng.randint(12, 140) * 1000} km", f"{rng.randint(1, 28):02d}/0{rng.randint(1, 6)}/2027"]
        for n in (3, 7, 9, 12)]
    blocks = [oh(1, "Fleet servicing schedule", 1),
              op("Vehicles are serviced every 15,000 km or 12 months"
                 "<text:change-start text:change-id=\"ct1\"/>, whichever comes first<text:change-end "
                 "text:change-id=\"ct1\"/>."),
              otable("Table1", rows), op(oframe_picture("Image1", "10000000000000400000002000ABCDEF.png", "Fleet logo")),
              op(oframe_object()), ot("Kilometres by vehicle are shown in the chart above.")]
    content = odt_content(blocks, [("ct1", "insertion", "Fleet Office", "")])
    data = odf_package("odt", content, odt_styles("Fleet", "Page"),
                       odf_meta("Fleet servicing schedule", ODF_CREATED, ODF_MODIFIED), rng,
                       pictures={"10000000000000400000002000ABCDEF.png": png(16, 8, (0, 120, 60))},
                       extra=odf_chart_object("Kilometres", ["Fleet 3", "Fleet 7", "Fleet 9", "Fleet 12"],
                                              [("km", [41000, 96000, 12000, 133000])]) + [("layout-cache", layout_cache())])
    return TestFile("o2-fleet-servicing.odt", "odt", True, "Fleet servicing schedule",
                    ["heading", "tracked change (role author)", "table", "picture", "chart"],
                    ["embedded chart object (Object 1, ObjectReplacements)", "layout-cache", "settings.xml",
                     "Configurations2 folders", "thumbnail"], data=data)


def o3_complaint_summary(rng) -> TestFile:
    planted = [Planted("Florian Easterbrook-Ng", "body paragraph"), Planted("Harriet Quilliam-Osei", "comment author only"),
               Planted("Desmond Varga-Pillay", "tracked change author only"), Planted("0491 571 491", "footnote"),
               Planted("j.tarrant-moss@example.org", "header")]
    blocks = [oh(1, "Complaint summary", 1),
              op("The complaint from Florian Easterbrook-Ng about parking was received on 01/12/2026"
                 + onote(1, "Callback number given: 0491 571 491.") + "."),
              op(oannotation(1, "Harriet Quilliam-Osei", "Check the parking permit register first.")
                 + "Parking officers reviewed the permit records"
                 '<office:annotation-end office:name="__Annotation__1"/>.'),
              op('The outcome<text:change-start text:change-id="ct1"/> letter was sent<text:change-end '
                 'text:change-id="ct1"/>.'),
              ]
    content = odt_content(blocks, [("ct1", "insertion", "Desmond Varga-Pillay", ""),
                                   ("ct2", "deletion", "Desmond Varga-Pillay", "pending")])
    data = odf_package("odt", content, odt_styles("Complaints: j.tarrant-moss@example.org", "Page"),
                       odf_meta("Complaint summary", ODF_CREATED, ODF_MODIFIED), rng,
                       extra=[("layout-cache", layout_cache()), ("Configurations2/accelerator/current.xml", b"")])
    return TestFile("o3-complaint-summary.odt", "odt", False, "Complaint summary",
                    ["heading", "footnote", "comment (annotation)", "tracked insertion and deletion", "header"],
                    ["layout-cache", "settings.xml", "empty Configurations2/accelerator/current.xml (older "
                     "LibreOffice)", "thumbnail"], planted, data)


def o4_accommodation_referral(rng) -> TestFile:
    planted = [Planted("Beatrix Holloway-Sun", "document creator and initial creator"),
               Planted("Augustin Pemberton-Ade", "custom document property"),
               Planted("15 Cassowary Court, Red Cliffs West VIC 3496", "table cell"),
               Planted("30/11/2004", "table cell")]
    blocks = [oh(1, "Accommodation referral", 1),
              ot("Referral to the regional housing service. Client details are in the table."),
              otable("Table1", [["Field", "Value"], ["Current address", "15 Cassowary Court, Red Cliffs West VIC 3496"],
                                ["Date of birth", "30/11/2004"], ["Program", "Certificate III in Individual Support"]]),
              ot("Consent to share was recorded on the intake form.")]
    data = odf_package("odt", odt_content(blocks), odt_styles("Student services", "Page"),
                       odf_meta("Accommodation referral", ODF_CREATED, ODF_MODIFIED, "Beatrix Holloway-Sun",
                                "Beatrix Holloway-Sun", [("Client", "Augustin Pemberton-Ade")]), rng)
    return TestFile("o4-accommodation-referral.odt", "odt", False, "Accommodation referral",
                    ["heading", "table", "document creator", "custom property"],
                    ["settings.xml", "Configurations2 folders", "thumbnail"], planted, data)


def s1_stores_inventory(rng) -> TestFile:
    rows = [["Code", "Item", "Bin", "On hand", "Reorder at"]]
    for i in range(10):
        rows.append([f"ST-{300 + i}", rng.choice(EQUIPMENT), f"B{rng.randint(1, 40):02d}", rng.randint(0, 60),
                     rng.randint(5, 15)])
    rows.append(["", "Total", "", F("SUM([.D2:.D11])", sum(r[3] for r in rows[1:])), ""])
    codes = [["Bin prefix", "Meaning"], ["B", "Main store"], ["W", "Workshop cage"]]
    sheets = [{"name": "Stock", "rows": rows, "validation": ("val1", 3), "cond": ("Stock.D2:Stock.D11", "<[.E2]"),
               "chart": "Stock.B1:Stock.B11 Stock.D1:Stock.D11"},
              {"name": "Codes", "rows": codes, "hidden": True}]
    content = ods_content(sheets, [("val1", 'of:cell-content-text-length()<4', "Bin", "Use the bin code, for "
                                    "example B07")], [("StockOnHand", "$Stock.$D$2", "$Stock.$D$2:.$D$11")])
    data = odf_package("ods", content, ODS_STYLES, odf_meta("Stores inventory", ODF_CREATED, ODF_MODIFIED), rng,
                       extra=odf_chart_object("On hand", [r[1] for r in rows[1:6]], [("On hand", [r[3] for r in rows[1:6]])]))
    return TestFile("s1-stores-inventory.ods", "ods", True, "Stores inventory",
                    ["two sheets", "hidden sheet", "formula", "named range", "validation", "conditional format",
                     "chart"], ["embedded chart object (Object 1, ObjectReplacements)", "settings.xml",
                                "Configurations2 folders", "thumbnail"], data=data)


def s2_excursion(rng) -> TestFile:
    planted = [Planted("Imogen Treloar-Baptiste", "sheet cell"), Planted("0491 571 804", "sheet cell"),
               Planted("Caspian Woodhouse-Lam", "sheet cell"), Planted("0491 572 549", "sheet cell"),
               Planted("Anneliese Ferraro-Quaid", "hidden sheet only"),
               Planted("anaphylaxis (tree nuts)", "hidden sheet only"),
               Planted("Marguerite Okafor-Lindqvist", "cell comment author only")]
    rows = [["Learner", "Permission", "Parent mobile"], ["Imogen Treloar-Baptiste", "Yes", "0491 571 804"],
            ["Caspian Woodhouse-Lam", "Yes", "0491 572 549"], ["Anneliese Ferraro-Quaid", "Pending", ""]]
    rows[3][0] = "Learner 3 (see medical)"
    sheets = [{"name": "Permissions", "rows": rows,
               "annotations": {(2, 2): ("Marguerite Okafor-Lindqvist", "Form received by email.")}},
              {"name": "Medical", "hidden": True, "rows": [["Learner", "Condition", "Action plan"],
                                                           ["Anneliese Ferraro-Quaid", "anaphylaxis (tree nuts)",
                                                            "Adrenaline injector in first aid kit"]]}]
    data = odf_package("ods", ods_content(sheets), ODS_STYLES,
                       odf_meta("Excursion permissions", ODF_CREATED, ODF_MODIFIED), rng)
    return TestFile("s2-excursion.ods", "ods", False, "Excursion permissions",
                    ["sheet", "hidden sheet", "cell comment"], ["settings.xml", "Configurations2 folders",
                                                                "thumbnail"], planted, data)


def s3_volunteer_roster(rng) -> TestFile:
    planted = [Planted("Thaddeus Moreland-Achike", "sheet cell"), Planted("t.moreland-achike@example.org", "sheet cell"),
               Planted("Rosalind Fairbairn-Ito", "sheet cell"), Planted("22/07/1998", "hidden column")]
    rows = [["Volunteer", "Email", "Shift", "Date of birth"],
            ["Thaddeus Moreland-Achike", "t.moreland-achike@example.org", "Saturday open day", "22/07/1998"],
            ["Rosalind Fairbairn-Ito", "r.fairbairn-ito@example.org", "Sunday open day", "05/01/1991"]]
    sheets = [{"name": "Roster", "rows": rows, "hidden_cols": [4]}]
    data = odf_package("ods", ods_content(sheets, named=[("Roster", "$Roster.$A$1", "$Roster.$A$1:.$D$3")]),
                       ODS_STYLES, odf_meta("Volunteer roster", ODF_CREATED, ODF_MODIFIED), rng)
    return TestFile("s3-volunteer-roster.ods", "ods", False, "Volunteer roster",
                    ["sheet", "hidden column", "named range"], ["settings.xml", "Configurations2 folders",
                                                                "thumbnail"], planted, data)


def i1_room_booking(rng) -> TestFile:
    pages = [{"title": "Booking a room", "bullets": ["Use the booking portal", "Book at least two days ahead"],
              "notes": ["Show the portal live if the network allows."]},
             {"title": "The steps", "group": ("Steps", ["Search", "Hold", "Confirm"]), "notes": []},
             {"title": "Questions", "notes": ["Point people to the timetabling inbox."]}]
    data = odf_package("odp", odp_content(pages), odp_styles("1000000000000018000000C0LOGO0001.png"),
                       odf_meta("Room booking procedure", ODF_CREATED, ODF_MODIFIED), rng,
                       pictures={"1000000000000018000000C0LOGO0001.png": png(24, 12)})
    return TestFile("i1-room-booking.odp", "odp", True, "Room booking procedure",
                    ["master page with logo", "bullets", "grouped shapes", "speaker notes"],
                    ["settings.xml", "Configurations2 folders", "thumbnail"], data=data)


def i2_mentoring(rng) -> TestFile:
    planted = [Planted("Benedikt Oyelaran-Shaw", "slide body"), Planted("m.castellanos-reid@example.org", "grouped shape"),
               Planted("Mirela Castellanos-Reid", "speaker notes only"), Planted("0491 572 665", "speaker notes only")]
    pages = [{"title": "Mentoring program launch", "bullets": ["Welcome, Benedikt Oyelaran-Shaw, our first mentor"],
              "notes": ["Mirela Castellanos-Reid coordinates the program; her mobile is 0491 572 665."]},
             {"title": "Getting in touch", "group": ("Contact", ["Program inbox", "m.castellanos-reid@example.org"]),
              "notes": []}]
    data = odf_package("odp", odp_content(pages), odp_styles(None),
                       odf_meta("Mentoring program launch", ODF_CREATED, ODF_MODIFIED), rng)
    return TestFile("i2-mentoring.odp", "odp", False, "Mentoring program launch",
                    ["bullets", "grouped shapes", "speaker notes"], ["settings.xml", "Configurations2 folders",
                                                                     "thumbnail"], planted, data)


def i3_apprentice_review(rng) -> TestFile:
    planted = [Planted("Jonah Kilbride-Asante", "table cell"), Planted("S7701177", "table cell"),
               Planted("62 Mulga Avenue, Robinvale Heights VIC 3549", "speaker notes only"),
               Planted("Fenella Rookwood-Achebe", "slide comment author only")]
    pages = [{"title": "Apprentice progress review",
              "table": [["Apprentice", "Student number", "Stage"], ["Jonah Kilbride-Asante", "S7701177", "Year 2"]],
              "notes": ["Site visit at 62 Mulga Avenue, Robinvale Heights VIC 3549 next month."],
              "comment": ("Fenella Rookwood-Achebe", "Confirm the employer has signed the plan.")},
             {"title": "Next steps", "bullets": ["Log book check", "Employer sign-off"], "notes": []}]
    data = odf_package("odp", odp_content(pages), odp_styles(None),
                       odf_meta("Apprentice progress review", ODF_CREATED, ODF_MODIFIED), rng)
    return TestFile("i3-apprentice-review.odp", "odp", False, "Apprentice progress review",
                    ["table", "speaker notes", "slide comment"], ["settings.xml", "Configurations2 folders",
                                                                  "thumbnail"], planted, data)


BUILDERS = (d1_equipment_audit, d2_network_status, d3_room_timetable, d4_incident_followup, d5_placement_letter,
            x1_equipment_register, x2_budget, x3_bus_timetable, x4_support_register, x5_casual_hours,
            p1_safety_induction, p2_enrolments, p3_team_update, p4_case_conference,
            o1_library_hours, o2_fleet_servicing, o3_complaint_summary, o4_accommodation_referral,
            s1_stores_inventory, s2_excursion, s3_volunteer_roster, i1_room_booking, i2_mentoring,
            i3_apprentice_review)


def build_all() -> list[TestFile]:
    """Every file, in a fixed order, from one seeded generator: the same call gives the same bytes."""
    rng = random.Random(SEED)
    return [builder(rng) for builder in BUILDERS]


def write_all(folder) -> list[TestFile]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise SystemExit(f"{folder}: not empty; the set is written only into an empty or new folder")
    files = build_all()
    for item in files:
        (folder / item.name).write_bytes(item.data)
    manifest = {"seed": SEED, "libraries": library_status(), "files": [
        {k: v for k, v in asdict(item).items() if k != "data"} for item in files]}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
    return files


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", required=True, help="an empty or new folder")
    args = parser.parse_args(argv)
    files = write_all(args.out)
    print(f"{len(files)} files ({sum(f.clean for f in files)} clean, "
          f"{sum(len(f.planted) for f in files)} planted values) in {args.out}")
    for name, state in library_status().items():
        print(f"  {name}: {state} (not used: the set is written with the standard library)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
