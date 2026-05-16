import sys
import fitz
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QScrollArea, QWidget,
    QFileDialog, QToolBar, QLabel, QSpinBox, QColorDialog,
    QPushButton, QVBoxLayout,
)
from PyQt6.QtGui import (
    QPixmap, QImage, QPainter, QPen, QColor,
    QAction, QKeySequence,
)
from PyQt6.QtCore import Qt, QPoint, QTimer


# ── Drawing Canvas ────────────────────────────────────────────────────────────

class DrawingCanvas(QWidget):
    def __init__(self, width, height):
        super().__init__()
        self.setFixedSize(width, height)
        self.canvas_pixmap = QPixmap(width, height)
        self.canvas_pixmap.fill(Qt.GlobalColor.transparent)
        self.drawing = False
        self.last_point = None
        self.tool = "pen"
        self.pen_color = QColor("#ef4444")
        self.pen_size = 4
        self.eraser_size = 20
        self.setStyleSheet("background: transparent;")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self.canvas_pixmap)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drawing = True
            self.last_point = event.pos()
            self._draw_segment(event.pos(), event.pos())

    def mouseMoveEvent(self, event):
        if self.drawing and self.last_point:
            self._draw_segment(self.last_point, event.pos())
            self.last_point = event.pos()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drawing = False
            self.last_point = None
            self.update()

    def _draw_segment(self, p1, p2):
        painter = QPainter(self.canvas_pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.tool == "eraser":
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            pen = QPen(Qt.GlobalColor.transparent, self.eraser_size,
                       Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                       Qt.PenJoinStyle.RoundJoin)
        elif self.tool == "highlighter":
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            col = QColor(self.pen_color)
            col.setAlpha(80)
            pen = QPen(col, self.pen_size * 6,
                       Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap,
                       Qt.PenJoinStyle.RoundJoin)
        else:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            pen = QPen(self.pen_color, self.pen_size,
                       Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                       Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(p1, p2)
        painter.end()
        self.update()

    def clear(self):
        self.canvas_pixmap.fill(Qt.GlobalColor.transparent)
        self.update()

    def get_annotations(self):
        return self.canvas_pixmap.copy()

    def restore_annotations(self, saved):
        self.canvas_pixmap = saved.copy()
        self.update()

    def wheelEvent(self, event):
        event.ignore()


# ── Page Slot ─────────────────────────────────────────────────────────────────
# Each page is a "slot" — a fixed-size box.
# When visible: shows the rendered PDF + drawing canvas.
# When offscreen: shows a blank placeholder to save memory.

class PageSlot(QWidget):
    """
    A placeholder widget for one PDF page.
    Actual rendering happens lazily when the slot scrolls into view.
    """
    def __init__(self, page_num, width, height):
        super().__init__()
        self.page_num   = page_num
        self.rendered   = False
        self.setFixedSize(width, height)
        self.setStyleSheet("background: white;")

        # These get created when we render
        self.page_label = None
        self.canvas     = None

    def render(self, qt_pixmap, tool, color, pen_size, eraser_size, saved_annotations):
        """Called when this slot becomes visible — creates the actual widgets."""
        if self.rendered:
            return

        w, h = self.width(), self.height()

        self.page_label = QLabel(self)
        self.page_label.setGeometry(0, 0, w, h)
        self.page_label.setPixmap(qt_pixmap)

        self.canvas = DrawingCanvas(w, h)
        self.canvas.setParent(self)
        self.canvas.move(0, 0)
        self.canvas.tool        = tool
        self.canvas.pen_color   = color
        self.canvas.pen_size    = pen_size
        self.canvas.eraser_size = eraser_size

        if saved_annotations:
            self.canvas.restore_annotations(saved_annotations)

        self.page_label.show()
        self.canvas.show()
        self.rendered = True

    def unrender(self, save_callback):
        """Called when slot scrolls far offscreen — frees memory."""
        if not self.rendered:
            return
        if self.canvas:
            save_callback(self.page_num, self.canvas.get_annotations())
            self.canvas.setParent(None)
            self.canvas = None
        if self.page_label:
            self.page_label.setParent(None)
            self.page_label = None
        self.rendered = False

    def wheelEvent(self, event):
        event.ignore()


# ── All Pages Container ───────────────────────────────────────────────────────

class AllPagesWidget(QWidget):
    """Stacks all PageSlots vertically. Only slots in view get rendered."""

    def __init__(self):
        super().__init__()
        self.setStyleSheet("background: #1c1c1c;")
        self.slots = []

    def setup(self, slots):
        GAP = 20
        y   = GAP
        max_w = max(s.width() for s in slots) if slots else 800

        for slot in slots:
            x = (max_w - slot.width()) // 2 + GAP
            slot.setParent(self)
            slot.move(x, y)
            slot.show()
            y += slot.height() + GAP

        self.slots = slots
        self.setFixedSize(max_w + GAP * 2, y)

    def wheelEvent(self, event):
        event.ignore()


# ── Smooth Scroll Area ────────────────────────────────────────────────────────

class SmoothScrollArea(QScrollArea):
    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        self.verticalScrollBar().setValue(
            self.verticalScrollBar().value() - delta
        )


# ── Main Window ───────────────────────────────────────────────────────────────

class MainWindow(QMainWindow):

    # How many pixels outside the visible area to keep rendered
    RENDER_MARGIN = 1500

    def __init__(self):
        super().__init__()
        self.setWindowTitle("PDF Annotator")
        self.resize(1100, 780)

        self.pdf_doc        = None
        self.current_page   = 0
        self.zoom           = 1.5
        self.slots          = []
        self.page_annotations = {}   # page_num → QPixmap
        self.current_tool   = "pen"
        self.current_color  = QColor("#ef4444")
        self.current_size   = 4

        # Timer to debounce scroll events (don't check every pixel moved)
        self._scroll_timer = QTimer()
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._check_visible_pages)

        self._build_toolbar()
        self._build_central()
        self._setup_shortcuts()

    # ── UI Building ───────────────────────────────────────────────────────────

    def _build_toolbar(self):
        tb = QToolBar("Main")
        tb.setMovable(False)
        self.addToolBar(tb)

        a = QAction("Open PDF", self)
        a.triggered.connect(self.open_pdf)
        tb.addAction(a)
        tb.addSeparator()

        prev_btn = QAction("< Prev", self)
        prev_btn.triggered.connect(self.prev_page)
        tb.addAction(prev_btn)

        self.page_label_widget = QLabel("  Page - / -  ")
        tb.addWidget(self.page_label_widget)

        next_btn = QAction("Next >", self)
        next_btn.triggered.connect(self.next_page)
        tb.addAction(next_btn)

        self.page_spin = QSpinBox()
        self.page_spin.setMinimum(1)
        self.page_spin.setMaximum(1)
        self.page_spin.setFixedWidth(60)
        self.page_spin.setToolTip("Jump to page — press Enter")
        self.page_spin.editingFinished.connect(self.jump_to_page)
        tb.addWidget(self.page_spin)
        tb.addSeparator()

        for label, tool in [("Pen", "pen"), ("Highlight", "highlighter"), ("Eraser", "eraser")]:
            a = QAction(label, self)
            a.triggered.connect(lambda checked, t=tool: self.set_tool(t))
            tb.addAction(a)
        tb.addSeparator()

        self.color_btn = QPushButton()
        self.color_btn.setFixedSize(28, 28)
        self.color_btn.setToolTip("Pick color")
        self._update_color_btn()
        self.color_btn.clicked.connect(self.pick_color)
        tb.addWidget(self.color_btn)

        tb.addWidget(QLabel("  Size:"))
        self.size_spin = QSpinBox()
        self.size_spin.setRange(1, 80)
        self.size_spin.setValue(self.current_size)
        self.size_spin.setFixedWidth(55)
        self.size_spin.valueChanged.connect(self.size_changed)
        tb.addWidget(self.size_spin)
        tb.addSeparator()

        zoom_out = QAction("- Zoom", self)
        zoom_out.triggered.connect(self.zoom_out)
        tb.addAction(zoom_out)

        self.zoom_label = QLabel("  150%  ")
        tb.addWidget(self.zoom_label)

        zoom_in = QAction("Zoom +", self)
        zoom_in.triggered.connect(self.zoom_in)
        tb.addAction(zoom_in)
        tb.addSeparator()

        clear_a = QAction("Clear Page", self)
        clear_a.triggered.connect(self.clear_page)
        tb.addAction(clear_a)

    def _build_central(self):
        self.scroll_area = SmoothScrollArea()
        self.scroll_area.setAlignment(
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.scroll_area.setStyleSheet("background: #1c1c1c; border: none;")
        self.scroll_area.setWidgetResizable(False)
        self.scroll_area.verticalScrollBar().valueChanged.connect(
            self._on_scroll)
        self.setCentralWidget(self.scroll_area)

    def _setup_shortcuts(self):
        for key, fn in [
            ("P", lambda: self.set_tool("pen")),
            ("H", lambda: self.set_tool("highlighter")),
            ("E", lambda: self.set_tool("eraser")),
            ("Left",  self.prev_page),
            ("Right", self.next_page),
            ("Ctrl+=", self.zoom_in),
            ("Ctrl+-", self.zoom_out),
        ]:
            a = QAction(self)
            a.setShortcut(QKeySequence(key))
            a.triggered.connect(fn)
            self.addAction(a)

    # ── PDF Loading ───────────────────────────────────────────────────────────

    def open_pdf(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open PDF", "", "PDF Files (*.pdf)")
        if not path:
            return
        if self.pdf_doc:
            self.pdf_doc.close()
        self.pdf_doc = fitz.open(path)
        self.page_annotations.clear()
        self.current_page = 0
        self.page_spin.setMaximum(len(self.pdf_doc))
        self._build_slots()

    def _build_slots(self):
        """
        Creates placeholder slots for every page without rendering them.
        Fast even for 700 pages — slots are just empty boxes until scrolled to.
        """
        if not self.pdf_doc:
            return

        self.slots = []

        for page_num in range(len(self.pdf_doc)):
            # Get page size without rendering (very fast)
            page   = self.pdf_doc[page_num]
            rect   = page.rect
            w      = int(rect.width  * self.zoom)
            h      = int(rect.height * self.zoom)
            slot   = PageSlot(page_num, w, h)
            self.slots.append(slot)

        container = AllPagesWidget()
        container.setup(self.slots)
        self.scroll_area.setWidget(container)

        total = len(self.pdf_doc)
        self.page_label_widget.setText(f"  Page 1 / {total}  ")
        self.page_spin.setValue(1)
        self.setWindowTitle(f"PDF Annotator — {total} pages")

        # Render the first visible pages immediately
        self._check_visible_pages()

    # ── Lazy Rendering ────────────────────────────────────────────────────────

    def _on_scroll(self, value):
        """Fires on every scroll event — debounced to avoid doing too much work."""
        self._update_page_counter()
        # Wait 80ms after scrolling stops before checking which pages to render
        self._scroll_timer.start(80)

    def _check_visible_pages(self):
        """
        Renders slots that are near the viewport.
        Unrenders slots that are far away (saves memory).
        """
        if not self.slots:
            return

        viewport_top    = self.scroll_area.verticalScrollBar().value()
        viewport_height = self.scroll_area.viewport().height()
        viewport_bottom = viewport_top + viewport_height

        render_top    = viewport_top    - self.RENDER_MARGIN
        render_bottom = viewport_bottom + self.RENDER_MARGIN

        for slot in self.slots:
            slot_top    = slot.pos().y()
            slot_bottom = slot_top + slot.height()

            in_range = slot_bottom >= render_top and slot_top <= render_bottom

            if in_range and not slot.rendered:
                self._render_slot(slot)
            elif not in_range and slot.rendered:
                slot.unrender(self._save_annotation)

    def _render_slot(self, slot):
        """Renders one page slot using PyMuPDF."""
        page   = self.pdf_doc[slot.page_num]
        matrix = fitz.Matrix(self.zoom, self.zoom)
        pix    = page.get_pixmap(matrix=matrix, alpha=False)

        qt_image  = QImage(pix.samples, pix.width, pix.height,
                           pix.stride, QImage.Format.Format_RGB888)
        qt_pixmap = QPixmap.fromImage(qt_image)

        saved = self.page_annotations.get(slot.page_num)

        slot.render(
            qt_pixmap,
            self.current_tool,
            self.current_color,
            self.current_size,
            self.current_size * 5,
            saved,
        )

    def _save_annotation(self, page_num, pixmap):
        """Called by a slot when it unrenders — saves its annotations."""
        self.page_annotations[page_num] = pixmap

    # ── Page Navigation ───────────────────────────────────────────────────────

    def _scroll_to_page(self, page_num):
        if not self.slots or page_num >= len(self.slots):
            return
        y = self.slots[page_num].pos().y() - 10
        self.scroll_area.verticalScrollBar().setValue(y)
        self.current_page = page_num

    def prev_page(self):
        if self.pdf_doc and self.current_page > 0:
            self._scroll_to_page(self.current_page - 1)

    def next_page(self):
        if self.pdf_doc and self.current_page < len(self.pdf_doc) - 1:
            self._scroll_to_page(self.current_page + 1)

    def jump_to_page(self):
        if not self.pdf_doc:
            return
        target = max(0, min(len(self.pdf_doc) - 1, self.page_spin.value() - 1))
        self._scroll_to_page(target)

    def _update_page_counter(self):
        if not self.slots or not self.pdf_doc:
            return
        scroll_y = self.scroll_area.verticalScrollBar().value()
        for i, slot in enumerate(self.slots):
            if slot.pos().y() + slot.height() > scroll_y:
                self.current_page = i
                total = len(self.pdf_doc)
                self.page_label_widget.setText(f"  Page {i + 1} / {total}  ")
                self.page_spin.setValue(i + 1)
                break

    # ── Tool Control ──────────────────────────────────────────────────────────

    def set_tool(self, tool):
        self.current_tool = tool
        for slot in self.slots:
            if slot.canvas:
                slot.canvas.tool = tool

    def size_changed(self, value):
        self.current_size = value
        for slot in self.slots:
            if slot.canvas:
                slot.canvas.pen_size    = value
                slot.canvas.eraser_size = value * 5

    def pick_color(self):
        color = QColorDialog.getColor(self.current_color, self, "Pick Color")
        if color.isValid():
            self.current_color = color
            self._update_color_btn()
            for slot in self.slots:
                if slot.canvas:
                    slot.canvas.pen_color = color

    def _update_color_btn(self):
        self.color_btn.setStyleSheet(
            f"background-color: {self.current_color.name()};"
            f"border: 2px solid #555; border-radius: 4px;")

    def clear_page(self):
        if self.slots and self.current_page < len(self.slots):
            slot = self.slots[self.current_page]
            if slot.canvas:
                slot.canvas.clear()
            self.page_annotations.pop(self.current_page, None)

    # ── Zoom ──────────────────────────────────────────────────────────────────

    ZOOM_STEPS = [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0]

    def _do_zoom(self, new_zoom):
        # Save all currently rendered annotations before rebuilding
        for slot in self.slots:
            if slot.rendered and slot.canvas:
                self.page_annotations[slot.page_num] = \
                    slot.canvas.get_annotations()
        page_before = self.current_page
        self.zoom = new_zoom
        self.zoom_label.setText(f"  {int(self.zoom * 100)}%  ")
        self._build_slots()
        self._scroll_to_page(page_before)

    def zoom_in(self):
        nxt = next((z for z in self.ZOOM_STEPS if z > self.zoom + 0.01), None)
        if nxt:
            self._do_zoom(nxt)

    def zoom_out(self):
        prv = next((z for z in reversed(self.ZOOM_STEPS) if z < self.zoom - 0.01), None)
        if prv:
            self._do_zoom(prv)

    # ── Cleanup ───────────────────────────────────────────────────────────────

    def closeEvent(self, event):
        if self.pdf_doc:
            self.pdf_doc.close()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
