"""Output helpers: xlsx (openpyxl), PNG charts + table images (matplotlib), PDF (matplotlib PdfPages)."""
from __future__ import annotations
from pathlib import Path
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment

HDR = PatternFill("solid", fgColor="1F3864"); TOT = PatternFill("solid", fgColor="D9E1F2")

def _fmt(v):
    if isinstance(v, float): return round(v, 2)
    return v

def table_xlsx(path, sheets, notes=None):
    """sheets: list of (name, cols[(key,label)], rows[dict])."""
    wb = openpyxl.Workbook(); wb.remove(wb.active)
    for name, cols, rows in sheets:
        ws = wb.create_sheet(name[:31])
        ws.append([c[1] for c in cols])
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF"); c.fill = HDR; c.alignment = Alignment(wrap_text=True)
        for r in rows:
            ws.append([_fmt(r.get(k)) for k, _ in cols])
            if str(r.get(cols[0][0], "")).upper().startswith("TOTAL"):
                for c in ws[ws.max_row]: c.fill = TOT; c.font = Font(bold=True)
        for i, (k, l) in enumerate(cols, 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(10, min(40, len(l) + 2))
        ws.freeze_panes = "B2"
    if notes:
        ws = wb.create_sheet("Notes")
        for n in notes: ws.append([n])
        ws.column_dimensions["A"].width = 160
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path

def _plt():
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt

def table_png(path, title, cols, rows, note=None, fontsize=7):
    plt = _plt()
    data = [[("" if r.get(k) is None else (f"{r[k]:,.2f}" if isinstance(r.get(k), float) else str(r[k]))) for k, _ in cols] for r in rows]
    fig_h = 1.2 + 0.28 * (len(rows) + 1) + (0.4 if note else 0)
    fig, ax = plt.subplots(figsize=(max(8, 1.05 * len(cols)), fig_h)); ax.axis("off")
    t = ax.table(cellText=data, colLabels=[c[1] for c in cols], loc="upper center", cellLoc="right")
    t.auto_set_font_size(False); t.set_fontsize(fontsize); t.scale(1, 1.3)
    for (i, j), cell in t.get_celld().items():
        if i == 0: cell.set_facecolor("#1F3864"); cell.set_text_props(color="white", weight="bold", wrap=True); cell.set_height(cell.get_height() * 2)
        elif data[i - 1][0].upper().startswith("TOTAL"): cell.set_facecolor("#D9E1F2"); cell.set_text_props(weight="bold")
    ax.set_title(title, fontsize=11, weight="bold", loc="left")
    if note: fig.text(0.01, 0.01, note, fontsize=7, wrap=True)
    fig.tight_layout(); fig.savefig(path, dpi=150); plt.close(fig)
    return path

def bar_png(path, title, labels, values, ref=None, ref_label=None, colors=None, xlabel=None):
    plt = _plt()
    fig, ax = plt.subplots(figsize=(8, 0.4 * len(labels) + 1.5))
    cols = colors or ["#2E7D32" if v >= 0 else "#C62828" for v in values]
    ax.barh(labels, values, color=cols)
    for i, v in enumerate(values): ax.text(v, i, f" {v:,.1f}", va="center", fontsize=8)
    if ref is not None: ax.axvline(ref, color="#F57C00", ls="--", label=ref_label); ax.legend(fontsize=8)
    ax.set_title(title, loc="left", weight="bold"); ax.invert_yaxis()
    if xlabel: ax.set_xlabel(xlabel)
    fig.tight_layout(); fig.savefig(path, dpi=150); plt.close(fig)
    return path

def pie_png(path, title, labels, values):
    plt = _plt()
    fig, ax = plt.subplots(figsize=(7, 5))
    ax.pie(values, labels=labels, autopct="%1.1f%%", textprops={"fontsize": 8}, startangle=90)
    ax.set_title(title, loc="left", weight="bold")
    fig.tight_layout(); fig.savefig(path, dpi=150); plt.close(fig)
    return path

def pngs_to_pdf(pdf_path, pngs):
    plt = _plt()
    from matplotlib.backends.backend_pdf import PdfPages
    import matplotlib.image as mpimg
    with PdfPages(pdf_path) as pdf:
        for p in pngs:
            img = mpimg.imread(p); h, w = img.shape[:2]
            fig = plt.figure(figsize=(11.69, 11.69 * h / w if w else 8.27))
            ax = fig.add_axes([0, 0, 1, 1]); ax.imshow(img); ax.axis("off")
            pdf.savefig(fig); plt.close(fig)
    return pdf_path
