"""Geração nativa de planilhas XLSX sem dependências externas."""
import io
import math
import re
import zipfile
from xml.sax.saxutils import escape
from storage import fail

NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}


def cell_name(col, row):
    name = ""
    col += 1
    while col:
        col, mod = divmod(col - 1, 26)
        name = chr(65 + mod) + name
    return name + str(row + 1)


def xmltext(s):
    return escape(re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", str(s)))


def make_xlsx(d):
    sheets = d.get("sheets")
    if not isinstance(sheets, list) or not 1 <= len(sheets) <= 20:
        fail("Planilha inválida.")
    total = 0
    names = set()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        declarations = []
        book = []
        rels = []
        for si, s in enumerate(sheets, 1):
            name = str(s.get("name", f"Planilha {si}"))[:31]
            name = re.sub(r"[\\/\?\*\[\]:]", " ", name).strip() or f"Planilha {si}"
            if name.lower() in names:
                fail("Nomes de aba duplicados.")
            names.add(name.lower())
            data = s.get("rows", [])
            if not isinstance(data, list):
                fail("Linhas inválidas.")
            total += len(data)
            if total > 200000:
                fail("Exportação limitada a 200.000 linhas.")
            body = []
            maxcol = 0
            money_cols = set(s.get("moneyCols", []))
            for ri, row in enumerate(data):
                if not isinstance(row, list) or len(row) > 100:
                    fail("Linha inválida ou acima de 100 colunas.")
                cells = []
                maxcol = max(maxcol, len(row))
                for ci, v in enumerate(row):
                    if v is None:
                        continue
                    ref = cell_name(ci, ri)
                    if ri == 0:
                        style = ' s="2"'
                    elif ci in money_cols and isinstance(v, (int, float)) and not isinstance(v, bool):
                        style = ' s="1"'
                    else:
                        style = ""
                    if isinstance(v, bool):
                        cells.append(f'<c r="{ref}" t="b"><v>{int(v)}</v></c>')
                    elif isinstance(v, (int, float)):
                        if not math.isfinite(v):
                            fail("Valor não finito no relatório.")
                        cells.append(f'<c r="{ref}"{style}><v>{v}</v></c>')
                    else:
                        if len(str(v)) > 32767:
                            fail("Texto acima do limite de uma célula Excel.")
                        cells.append(
                            f'<c r="{ref}"{style} t="inlineStr"><is><t xml:space="preserve">{xmltext(v)}</t></is></c>'
                        )
                body.append(f'<row r="{ri + 1}">{"".join(cells)}</row>')
            widths = s.get("widths", [])
            cols = "".join(
                f'<col min="{i + 1}" max="{i + 1}" width="{max(5, min(float(w), 100))}" customWidth="1"/>'
                for i, w in enumerate(widths[:100])
                if isinstance(w, (int, float)) and math.isfinite(w)
            )
            filt = (
                f'<autoFilter ref="A1:{cell_name(maxcol - 1, len(data) - 1)}"/>'
                if data and maxcol and s.get("filter")
                else ""
            )
            xml = (
                f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<worksheet xmlns="{NS["m"]}"><sheetViews><sheetView workbookViewId="0"/></sheetViews>'
                f'<cols>{cols}</cols><sheetData>{"".join(body)}</sheetData>{filt}</worksheet>'
            )
            z.writestr(f"xl/worksheets/sheet{si}.xml", xml)
            declarations.append(
                f'<Override PartName="/xl/worksheets/sheet{si}.xml" '
                f'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            book.append(
                f'<sheet name="{xmltext(name).replace(chr(34), "&quot;")}" sheetId="{si}" r:id="rId{si}"/>'
            )
            rels.append(
                f'<Relationship Id="rId{si}" Type="{NS["r"]}/worksheet" Target="worksheets/sheet{si}.xml"/>'
            )
        rels.append(f'<Relationship Id="rIdStyle" Type="{NS["r"]}/styles" Target="styles.xml"/>')
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            f'{"".join(declarations)}</Types>',
        )
        z.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{NS["r"]}/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        z.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<workbook xmlns="{NS["m"]}" xmlns:r="{NS["r"]}"><sheets>{"".join(book)}</sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{"".join(rels)}</Relationships>',
        )
        z.writestr(
            "xl/styles.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<styleSheet xmlns="{NS["m"]}">'
            '<numFmts count="1"><numFmt numFmtId="164" formatCode="&quot;R$&quot; #,##0.00"/></numFmts>'
            '<fonts count="2">'
            '<font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
            "</fonts>"
            '<fills count="3">'
            '<fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FF0F172A"/></patternFill></fill>'
            "</fills>"
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="3">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
            '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
            "</cellXfs></styleSheet>",
        )
    return out.getvalue()
