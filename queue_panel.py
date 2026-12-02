"""Tk controls for the local Question Queue preview."""

from copy import deepcopy
import tkinter as tk
from tkinter import font, messagebox, simpledialog, ttk

from question_queue import QueueStore


def resolved_icon(parent, size, gutter, checked):
    image = tk.PhotoImage(master=parent, width=gutter, height=size)
    stroke = max(1, round(size / 9))
    image.put("#2463a4" if checked else "#737e8b", to=(1, 1, size - 1, size - 1))
    if not checked:
        image.put("#ffffff", to=(1 + stroke, 1 + stroke, size - 1 - stroke, size - 1 - stroke))
    else:
        # Draw the two segments of the checkmark at the current DPI.
        left = round(size * .245)
        pixels = [(x, round(min(size * .265 + x, size * 1.08 - x)))
                  for x in range(left, size - left)]
        top = min(y for _, y in pixels)
        bottom = max(y for _, y in pixels) + stroke - 1
        shift = round((size - 1 - top - bottom) / 2)
        for x, y in pixels:
            image.put("#ffffff", to=(x, y + shift, x + 1, y + shift + stroke))
    return image


class HoverHint:
    def __init__(self, parent):
        self.parent = parent
        self.key = self.timer = self.window = None

    def start(self, key, text, event):
        if key != self.key:
            self.clear()
            self.key = key
            self.timer = self.parent.after(1000, self.show, text, event.x_root, event.y_root)

    def show(self, text, x, y):
        self.timer = None
        if not self.parent.winfo_ismapped():
            self.clear()
            return
        self.window = tk.Toplevel(self.parent, takefocus=False)
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        label = tk.Label(self.window, text=text, background="#182230", foreground="#ffffff",
                         padx=7, pady=4, font="TkDefaultFont")
        label.pack()
        width = label.winfo_reqwidth()
        right_edge = self.parent.winfo_rootx() + self.parent.winfo_width()
        left = x + 12 if x + 12 + width <= right_edge else x - 10 - width
        self.window.geometry(f"{left:+d}{y + 18:+d}")

    def clear(self):
        if self.timer is not None:
            self.parent.after_cancel(self.timer)
        if self.window is not None:
            self.window.destroy()
        self.key = self.timer = self.window = None


class QueuePanel(ttk.Frame):
    def __init__(self, parent, path, show_panel, question_badge):
        super().__init__(parent, padding=(12, 10, 12, 10))
        self.show_panel = show_panel
        self.question_badge = question_badge
        self.hint = HoverHint(self)
        self.row_labels = {}
        self.badge_selection = ()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(6, weight=1)
        self.chapter_name = tk.StringVar()
        self.hide_resolved = tk.BooleanVar(value=False)
        self.feedback = tk.StringVar()
        self.form_target = 0
        self.next_draft = -1
        self.drafts = {}
        self.hovered_row = ""
        self.hovered_move = None
        self.pressed_move = None
        self.drag_origin = None
        self.drop_row = ""
        self.store = QueueStore(path)

        ttk.Label(self, text="Question Queue", font=("Segoe UI", 13, "bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 7))
        chapters = ttk.Frame(self)
        chapters.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        chapters.columnconfigure(1, weight=1)
        ttk.Label(chapters, text="Chapter").grid(row=0, column=0, padx=(0, 7))
        self.chapter_picker = ttk.Combobox(chapters, state="readonly", textvariable=self.chapter_name,
                                          width=15)
        self.chapter_picker.grid(row=0, column=1, sticky="ew")
        self.chapter_picker.bind("<<ComboboxSelected>>", self.select_chapter)
        ttk.Button(chapters, text="New", command=self.create_chapter).grid(row=0, column=2, padx=4)
        ttk.Button(chapters, text="Rename", command=self.rename_chapter).grid(row=0, column=3)

        capture = ttk.Frame(self)
        capture.grid(row=2, column=0, sticky="ew")
        capture.columnconfigure(0, weight=1)
        ttk.Label(capture, text="Question").grid(row=0, column=0, sticky="w")
        self.question_text = tk.Text(capture, height=3, width=1, wrap="word", undo=True,
                                     font="TkDefaultFont")
        self.question_text.grid(row=1, column=0, sticky="ew", pady=(3, 6))
        ttk.Label(capture, text="Reading context (optional)").grid(row=2, column=0, sticky="w")
        self.context_text = tk.Text(capture, height=3, width=1, wrap="word", undo=True,
                                    font="TkDefaultFont")
        self.context_text.grid(row=3, column=0, sticky="ew", pady=(3, 6))

        capture_actions = ttk.Frame(self)
        capture_actions.grid(row=3, column=0, sticky="ew")
        self.save_button = ttk.Button(capture_actions, text="Add question", command=self.save_question)
        self.save_button.pack(side="left")
        ttk.Button(capture_actions, text="New question", command=self.new_question).pack(side="left", padx=5)
        self.draft_picker = ttk.Menubutton(capture_actions, text="New drafts")
        self.draft_menu = tk.Menu(self.draft_picker, tearoff=False)
        self.draft_picker.configure(menu=self.draft_menu)
        self.draft_picker.pack(side="left")
        self.draft_picker.state(["disabled"])

        list_header = ttk.Frame(self)
        list_header.grid(row=5, column=0, sticky="ew", pady=(10, 4))
        self.list_title = ttk.Label(list_header)
        self.list_title.pack(side="left")
        ttk.Checkbutton(list_header, text="Hide resolved", variable=self.hide_resolved,
                        command=self.refresh).pack(side="right")
        listing = ttk.Frame(self)
        listing.grid(row=6, column=0, sticky="nsew")
        self.tree_style = ttk.Style(self)
        item_layout = self.tree_style.layout("Treeview.Item")
        for _, options in item_layout:
            options["children"] = [child for child in options.get("children", ())
                                   if not child[0].endswith(".indicator")]
        self.tree_style.layout("Queue.Treeview.Item", item_layout)
        self.questions = ttk.Treeview(listing, columns=("moves",), show="tree", style="Queue.Treeview",
                                      selectmode="browse", height=4)
        self.questions.column("#0", width=230, stretch=True)
        self.move_width = round(self.winfo_fpixels("0.32i"))
        self.drag_threshold = max(4, round(self.winfo_fpixels("0.05i")))
        self.questions.column("moves", width=self.move_width, minwidth=self.move_width, stretch=False)
        icon_size = max(10, round(self.winfo_fpixels("0.17i")))
        gutter = round(self.winfo_fpixels("0.25i"))
        self.checkbox_hit_width = icon_size + round(self.winfo_fpixels("0.05i"))
        self.resolved_icons = {state: resolved_icon(self, icon_size, gutter, state) for state in (False, True)}
        # A shared overlay aligns the chevrons and gives each one its own hover style.
        self.move_controls = tk.Canvas(self.questions, borderwidth=0, highlightthickness=0)
        self.move_controls.bind("<Motion>", self.hover_move)
        self.move_controls.bind("<Leave>", self.leave_questions)
        self.move_controls.bind("<ButtonPress-1>", self.press_move)
        self.move_controls.bind("<ButtonRelease-1>", self.release_move)
        self.resolved_font = font.nametofont("TkDefaultFont").copy()
        self.resolved_font.configure(overstrike=True)
        self.resolved_color = "#7b8593"
        self.questions.tag_configure("resolved", font=self.resolved_font, foreground=self.resolved_color)
        self.questions.tag_configure("drop", background="#dcecff")
        self.question_scrollbar = ttk.Scrollbar(listing, orient="vertical", command=self.questions.yview)
        self.questions.configure(yscrollcommand=self.queue_scrolled)
        self.question_scrollbar.pack(side="right", fill="y")
        self.questions.pack(side="left", fill="both", expand=True)
        self.questions.bind("<<TreeviewSelect>>", self.update_actions)
        self.questions.bind("<Motion>", self.hover_question)
        self.questions.bind("<Leave>", self.leave_questions)
        self.questions.bind("<Configure>", lambda _: self.set_hover(""))
        self.questions.bind("<Unmap>", lambda _: self.set_hover(""))
        self.questions.bind("<ButtonPress-1>", self.press_question)
        self.questions.bind("<B1-Motion>", self.drag_question)
        self.questions.bind("<ButtonRelease-1>", self.release_question)
        self.questions.bind("<Double-Button-1>", self.double_click_question)
        self.questions.bind("<Return>", self.edit_question)
        self.questions.bind("<space>", self.toggle_resolved)
        self.questions.bind("<Control-Up>", lambda _: self.move(-1))
        self.questions.bind("<Control-Down>", lambda _: self.move(1))
        self.questions.bind("<Control-Shift-Return>", self.copy_prompt)

        review = ttk.Frame(self)
        review.grid(row=7, column=0, sticky="ew", pady=(5, 8))
        self.edit_button = ttk.Button(review, text="Edit", width=6, command=self.edit_question)
        self.delete_button = ttk.Button(review, text="Delete", width=6, command=self.delete_question)
        for button in (self.edit_button, self.delete_button):
            button.pack(side="left", padx=(0, 3))

        prompt_actions = ttk.Frame(self)
        prompt_actions.grid(row=8, column=0, sticky="ew")
        self.preview_button = ttk.Button(prompt_actions, text="Preview prompt", command=self.preview_prompt)
        self.copy_button = ttk.Button(prompt_actions, text="Copy study prompt", command=self.copy_prompt)
        self.preview_button.pack(side="left")
        self.copy_button.pack(side="left", padx=(5, 0))
        ttk.Label(self, textvariable=self.feedback, wraplength=335).grid(row=9, column=0, sticky="w", pady=(4, 0))

        for field in (self.question_text, self.context_text):
            field.bind("<Control-Return>", self.save_question)
            field.bind("<Control-Shift-Return>", self.copy_prompt)
        window = self.winfo_toplevel()
        for keysym in ("q", "Q"):
            window.bind(f"<Alt-Shift-KeyPress-{keysym}>", self.focus_capture, add=True)
        window.bind("<Control-Shift-Return>", self.copy_prompt, add=True)
        self.refresh()

    @property
    def chapter(self):
        queue = self.store.queue
        return next(chapter for chapter in queue.chapters if chapter.id == queue.active_id)

    def refresh(self, selection=None):
        chapter = self.chapter
        chapters = self.store.queue.chapters
        self.chapter_picker.configure(values=[item.name for item in chapters])
        self.chapter_picker.current(chapters.index(chapter))
        old_selection = self.questions.selection()
        self.set_hover("")
        self.questions.delete(*self.questions.get_children())
        self.row_labels.clear()
        self.drop_row = ""
        self.drag_origin = None
        count = sum(not item.resolved for item in chapter.questions)
        self.list_title.configure(text=f"{count} open")
        key = str(selection) if selection is not None else next(iter(old_selection), "")
        for position, item in enumerate(chapter.questions, 1):
            if item.resolved and self.hide_resolved.get():
                continue
            preview = " ".join(item.text.split())
            row = str(item.number)
            label = f"Resolved · {preview}" if item.resolved else preview
            self.row_labels[row] = f"Q{position}", item.resolved, label
            text, image = self.row_display(row, row == key)
            self.questions.insert("", "end", iid=row, text=text, image=image,
                                  tags=("resolved",) if item.resolved else ())
        if self.questions.exists(key) and key:
            self.questions.selection_set(key)
            self.questions.focus(key)
            self.questions.see(key)
        for button in (self.preview_button, self.copy_button):
            button.state(["!disabled" if count else "disabled"])
        self.update_actions()

    def row_display(self, row, selected):
        identifier, resolved, label = self.row_labels[row]
        if selected:
            color = self.tree_style.lookup("Queue.Treeview", "foreground", ("selected",), default="#ffffff")
        elif resolved:
            color = self.resolved_color
        else:
            color = self.tree_style.lookup("Queue.Treeview", "foreground", default="#182230")
        marker = self.resolved_icons[resolved]
        try:
            return label, self.question_badge.image(identifier, color, marker)
        except OSError:
            return f"{identifier} · {label}", marker

    def change(self, edit, selection=None):
        candidate = deepcopy(self.store.queue)
        chapter = next(item for item in candidate.chapters if item.id == candidate.active_id)
        edit(candidate, chapter)
        try:
            self.store.save(candidate)
        except OSError as error:
            self.feedback.set(str(error))
            self.refresh()
            return False
        self.feedback.set("")
        self.refresh(selection)
        return True

    def select_chapter(self, _event):
        index = self.chapter_picker.current()
        if index >= 0 and self.store.queue.chapters[index].id != self.chapter.id:
            self.remember_form()
            if self.change(lambda queue, _: setattr(queue, "active_id", queue.chapters[index].id), ""):
                self.load_new_form()

    def chapter_name_dialog(self, title, initial=""):
        name = simpledialog.askstring(title, "Chapter name", initialvalue=initial, parent=self)
        if name is not None:
            name = name.strip()
            if name and len(name) <= 120 and all(
                    chapter.name.casefold() != name.casefold() for chapter in self.store.queue.chapters):
                return name
            if name != initial:
                self.feedback.set("Enter a unique chapter name of up to 120 characters.")
        return None

    def create_chapter(self):
        name = self.chapter_name_dialog("New chapter")
        if name:
            self.remember_form()
            if self.change(lambda queue, _: queue.create(name), ""):
                self.load_new_form()

    def rename_chapter(self):
        name = self.chapter_name_dialog("Rename chapter", self.chapter.name)
        if name:
            self.change(lambda _, chapter: setattr(chapter, "name", name))

    def selected_number(self):
        selection = self.questions.selection()
        return int(selection[0]) if selection else None

    def update_actions(self, _event=None):
        number = self.selected_number()
        item = next((item for item in self.chapter.questions if item.number == number), None)
        for button, enabled in ((self.edit_button, item),
                                (self.delete_button, item is not None and not item.resolved)):
            button.state(["!disabled" if enabled else "disabled"])
        selection = self.questions.selection()
        for row in set(self.badge_selection).symmetric_difference(selection):
            if row in self.row_labels:
                label, image = self.row_display(row, row in selection)
                self.questions.item(row, text=label, image=image)
        self.badge_selection = selection
        if self.hovered_row:
            self.draw_moves()

    def save_question(self, _event=None):
        text = self.question_text.get("1.0", "end-1c").strip()
        context = self.context_text.get("1.0", "end-1c").strip()
        if not text:
            self.feedback.set("Enter a question.")
            self.question_text.focus_set()
            return "break"
        if len(text) > 4000 or len(context) > 6000:
            self.feedback.set("Use up to 4,000 characters for the question and 6,000 for context.")
            return "break"
        number = self.editing if self.editing is not None else self.chapter.next_number

        def save(_, chapter):
            if self.editing is None:
                chapter.add(text, context)
            else:
                item = next(item for item in chapter.questions if item.number == number)
                item.text, item.context = text, context

        if self.change(save, number):
            self.drafts.pop((self.chapter.id, self.form_target), None)
            self.load_new_form()
            self.feedback.set(f"Saved {self.chapter.question_label(number)} in {self.chapter.name}.")
        return "break"

    @property
    def editing(self):
        return self.form_target if self.form_target > 0 else None

    def saved_fields(self, target):
        if target <= 0:
            return "", ""
        item = next(item for item in self.chapter.questions if item.number == target)
        return item.text, item.context

    def remember_form(self):
        values = (self.question_text.get("1.0", "end-1c"), self.context_text.get("1.0", "end-1c"))
        key = self.chapter.id, self.form_target
        if values == self.saved_fields(self.form_target):
            self.drafts.pop(key, None)
        else:
            self.drafts[key] = values

    def load_form(self, target):
        self.form_target = target
        values = self.drafts.get((self.chapter.id, target))
        if values is None:
            values = self.saved_fields(target)
        for field, content in zip((self.question_text, self.context_text), values):
            field.delete("1.0", "end")
            field.insert("1.0", content)
            field.edit_reset()
        label = f"Save {self.chapter.question_label(target)}" if self.editing is not None else "Add question"
        self.save_button.configure(text=label)
        self.update_drafts_menu()
        self.feedback.set("")
        self.question_text.focus_set()

    def load_new_form(self):
        self.load_form(self.next_draft)
        self.next_draft -= 1

    def new_question(self):
        self.remember_form()
        self.load_new_form()

    def switch_form(self, target):
        if target != self.form_target:
            self.remember_form()
            self.load_form(target)

    def update_drafts_menu(self):
        self.draft_menu.delete(0, "end")
        for (chapter_id, target), (text, context) in reversed(self.drafts.items()):
            if chapter_id == self.chapter.id and target <= 0 and target != self.form_target:
                preview = " ".join((text.strip() or context).split())
                label = preview[:50] + ("…" if len(preview) > 50 else "")
                self.draft_menu.add_command(label=label or "Untitled draft",
                                            command=lambda target=target: self.switch_form(target))
        self.draft_picker.state(["disabled" if self.draft_menu.index("end") is None else "!disabled"])

    def edit_question(self, _event=None):
        number = self.selected_number()
        if number is not None:
            self.switch_form(number)
        return "break"

    def toggle_resolved(self, _event=None):
        number = self.selected_number()

        def toggle(_, chapter):
            item = next(item for item in chapter.questions if item.number == number)
            item.resolved = not item.resolved

        if number is not None:
            self.change(toggle, number)
        return "break"

    def set_hover(self, row):
        if not row or row != self.hovered_row:
            self.hint.clear()
        if row == self.hovered_row:
            return
        self.hovered_row = row
        self.hovered_move = self.pressed_move = None
        bounds = self.questions.bbox(row, "moves") if row else ()
        if not bounds:
            self.move_controls.place_forget()
            return
        x, y, width, height = bounds
        self.move_controls.place(x=x, y=y, width=width, height=height)
        self.draw_moves()

    def queue_scrolled(self, first, last):
        self.question_scrollbar.set(first, last)
        self.set_hover("")

    def move_target(self, row, direction):
        rows = self.questions.get_children()
        target = self.questions.index(row) + direction
        return rows[target] if 0 <= target < len(rows) else ""

    def move_slots(self):
        return tuple(direction for direction in (-1, 1) if self.move_target(self.hovered_row, direction))

    def draw_moves(self):
        bounds = self.questions.bbox(self.hovered_row, "moves")
        if not bounds:
            self.set_hover("")
            return
        controls = self.move_controls
        selected = self.hovered_row in self.questions.selection()
        state = ("selected",) if selected else ()
        fallback = "#dcecff" if selected else "#ffffff"
        background = self.tree_style.lookup("Treeview", "background", state, default=fallback)
        controls.configure(background=background, cursor="hand2" if self.hovered_move else "")
        controls.delete("all")
        _, _, width, height = bounds
        directions = self.move_slots()
        slot_height = height / max(1, len(directions))
        center = width // 2
        span = max(3, round(width * .19))
        rise = max(1, round(height * .075))
        stroke = max(1, round(width * .0625))
        for cell, direction in enumerate(directions):
            top = round(cell * slot_height)
            bottom = round((cell + 1) * slot_height)
            middle = (top + bottom) // 2
            active = direction == self.hovered_move
            controls.create_rectangle(2, top + 1, width - 2, bottom - 1,
                                      fill="#dcecff" if active else "#f2f5f8", outline="")
            controls.create_line(center - span, middle - direction * rise, center, middle + direction * rise,
                                 center + span, middle - direction * rise, joinstyle="round", capstyle="round",
                                 fill="#182230" if active else "#647284",
                                 width=stroke)

    def move_at(self, event):
        controls = self.move_controls
        if (self.hovered_row and 0 <= event.x < controls.winfo_width()
                and 0 <= event.y < controls.winfo_height()):
            directions = self.move_slots()
            if directions:
                lower = len(directions) == 2 and event.y >= round(controls.winfo_height() / 2)
                return directions[int(lower)]
        return None

    def hover_move(self, event):
        direction = self.move_at(event)
        if direction != self.hovered_move:
            self.hovered_move = direction
            self.draw_moves()
        if direction is None:
            self.hint.clear()
        else:
            self.hint.start((self.hovered_row, direction), "Move up" if direction == -1 else "Move down", event)

    def press_move(self, event):
        self.hint.clear()
        self.pressed_move = self.move_at(event)

    def release_move(self, event):
        direction = self.move_at(event)
        if direction is not None and direction == self.pressed_move:
            row = self.hovered_row
            y = self.move_controls.winfo_y() + event.y
            self.questions.focus_set()
            self.reorder(row, self.move_target(row, direction))
            self.set_hover(self.questions.identify_row(y))
            if self.hovered_row:
                self.hover_move(event)
        self.pressed_move = None

    def leave_questions(self, event):
        self.hint.clear()
        x = event.x_root - self.questions.winfo_rootx()
        y = event.y_root - self.questions.winfo_rooty()
        if not 0 <= x < self.questions.winfo_width() or self.questions.identify_row(y) != self.hovered_row:
            self.set_hover("")
        elif event.widget is self.move_controls and self.hovered_move is not None:
            self.hovered_move = None
            self.draw_moves()

    def hover_question(self, event):
        row = self.questions.identify_row(event.y)
        self.set_hover(row)
        if row and self.over_checkbox(event, row):
            resolved = self.row_labels[row][1]
            self.hint.start((row, "resolved"), "Reopen" if resolved else "Resolve", event)
        else:
            self.hint.clear()

    def over_checkbox(self, event, row):
        bounds = self.questions.bbox(row, "#0") if row else ()
        return bool(bounds and 0 <= event.x - bounds[0] < self.checkbox_hit_width)

    def press_question(self, event):
        self.hint.clear()
        row = self.questions.identify_row(event.y)
        if self.over_checkbox(event, row):
            self.questions.focus_set()
            self.questions.focus(row)
            self.questions.selection_set(row)
            return self.toggle_resolved()
        self.drag_origin = (row, event.x, event.y) if row else None

    def double_click_question(self, event):
        row = self.questions.identify_row(event.y)
        if self.over_checkbox(event, row):
            return "break"
        if row:
            self.questions.selection_set(row)
            self.switch_form(int(row))
            return "break"

    def set_drop_row(self, row):
        if row == self.drop_row:
            return
        for key, add in ((self.drop_row, False), (row, True)):
            if key:
                tags = tuple(tag for tag in self.questions.item(key, "tags") if tag != "drop")
                self.questions.item(key, tags=tags + ("drop",) if add else tags)
        self.drop_row = row

    def drag_question(self, event):
        if self.drag_origin is None:
            return
        source, x, y = self.drag_origin
        if not self.drop_row and max(abs(x - event.x), abs(y - event.y)) < self.drag_threshold:
            return
        self.set_hover("")
        height = self.questions.winfo_height()
        if 0 <= event.x < self.questions.winfo_width():
            if event.y < 12:
                self.questions.yview_scroll(-1, "units")
            elif event.y >= height - 12:
                self.questions.yview_scroll(1, "units")
            target = self.questions.identify_row(max(0, min(event.y, height - 2)))
        else:
            target = ""
        self.set_drop_row(target if target != source else "")
        return "break"

    def release_question(self, event):
        origin, target = self.drag_origin, self.drop_row
        self.drag_origin = None
        self.set_drop_row("")
        if origin is not None and target and 0 <= event.x < self.questions.winfo_width():
            self.reorder(origin[0], target)
            self.hover_question(event)
            return "break"

    def move(self, direction):
        selection = self.questions.selection()
        if selection:
            target = self.move_target(selection[0], direction)
            if target:
                self.reorder(selection[0], target)
        return "break"

    def reorder(self, source, target):
        numbers = [int(key) for key in self.questions.get_children()]
        start, end = numbers.index(int(source)), numbers.index(int(target))
        if start == end:
            return
        visible_numbers = set(numbers)

        def apply_order(_, chapter):
            positions = [i for i, item in enumerate(chapter.questions) if item.number in visible_numbers]
            visible = [chapter.questions[i] for i in positions]
            visible.insert(end, visible.pop(start))
            for position, item in zip(positions, visible):
                chapter.questions[position] = item

        if self.change(apply_order, int(source)) and self.editing is not None:
            self.save_button.configure(text=f"Save {self.chapter.question_label(self.editing)}")

    def delete_question(self):
        number = self.selected_number()
        item = next((item for item in self.chapter.questions if item.number == number), None)
        if item is None or item.resolved:
            return
        if not messagebox.askyesno("Delete question", f"Delete {self.chapter.question_label(number)}?", parent=self):
            return
        if self.editing == number:
            self.remember_form()
        if self.change(lambda _, chapter: chapter.delete_open(number)):
            draft = self.drafts.pop((self.chapter.id, number), None)
            if draft is not None:
                self.drafts[self.chapter.id, self.next_draft] = draft
                self.next_draft -= 1
                self.update_drafts_menu()
            if self.editing == number:
                self.load_new_form()
            elif self.editing is not None:
                self.save_button.configure(text=f"Save {self.chapter.question_label(self.editing)}")

    def focus_capture(self, _event=None):
        self.show_panel()
        self.question_text.focus_set()
        return "break"

    def copy_prompt(self, _event=None):
        prompt = self.chapter.study_prompt()
        if prompt:
            self.copy_text(prompt)
        return "break"

    def copy_text(self, prompt):
        self.clipboard_clear()
        self.clipboard_append(prompt)
        self.feedback.set("Study prompt copied.")

    def preview_prompt(self):
        prompt = self.chapter.study_prompt()
        if not prompt:
            return
        dialog = tk.Toplevel(self)
        dialog.title("Study prompt")
        dialog.transient(self.winfo_toplevel())
        dialog.geometry("610x450")
        body = ttk.Frame(dialog, padding=10)
        body.pack(fill="both", expand=True)
        text = tk.Text(body, wrap="word", font="TkDefaultFont")
        scroll = ttk.Scrollbar(body, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.insert("1.0", prompt)
        text.configure(state="disabled")
        actions = ttk.Frame(dialog, padding=(10, 0, 10, 10))
        actions.pack(fill="x")
        ttk.Button(actions, text="Copy study prompt", command=lambda: self.copy_text(prompt)).pack(side="left")
        ttk.Button(actions, text="Close", command=dialog.destroy).pack(side="right")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
