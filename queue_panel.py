"""Tk controls for the local Question Queue preview."""

from copy import deepcopy
import tkinter as tk
from tkinter import font, messagebox, simpledialog, ttk

from question_queue import QueueStore


class QueuePanel(ttk.Frame):
    def __init__(self, parent, path, show_panel):
        super().__init__(parent, padding=(12, 10, 12, 10))
        self.show_panel = show_panel
        self.columnconfigure(0, weight=1)
        self.rowconfigure(6, weight=1)
        self.chapter_name = tk.StringVar()
        self.show_resolved = tk.BooleanVar()
        self.feedback = tk.StringVar()
        self.editing = None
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
        self.cancel_button = ttk.Button(capture_actions, text="Cancel edit", command=self.reset_form)

        list_header = ttk.Frame(self)
        list_header.grid(row=5, column=0, sticky="ew", pady=(10, 4))
        self.list_title = ttk.Label(list_header)
        self.list_title.pack(side="left")
        ttk.Checkbutton(list_header, text="Show resolved", variable=self.show_resolved,
                        command=self.refresh).pack(side="right")
        listing = ttk.Frame(self)
        listing.grid(row=6, column=0, sticky="nsew")
        self.questions = ttk.Treeview(listing, show="tree", selectmode="browse", height=4)
        self.questions.column("#0", width=230, stretch=True)
        self.resolved_font = font.nametofont("TkDefaultFont").copy()
        self.resolved_font.configure(overstrike=True)
        self.questions.tag_configure("resolved", font=self.resolved_font, foreground="#7b8593")
        scroll = ttk.Scrollbar(listing, orient="vertical", command=self.questions.yview)
        self.questions.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.questions.pack(side="left", fill="both", expand=True)
        self.questions.bind("<<TreeviewSelect>>", self.update_actions)
        self.questions.bind("<Double-Button-1>", self.edit_question)
        self.questions.bind("<Return>", self.edit_question)
        self.questions.bind("<Control-Shift-Return>", self.copy_prompt)

        review = ttk.Frame(self)
        review.grid(row=7, column=0, sticky="ew", pady=(5, 8))
        self.edit_button = ttk.Button(review, text="Edit", width=6, command=self.edit_question)
        self.resolve_button = ttk.Button(review, text="Resolve", width=9, command=self.toggle_resolved)
        self.up_button = ttk.Button(review, text="Move up", width=8, command=lambda: self.move(-1))
        self.down_button = ttk.Button(review, text="Move down", width=10, command=lambda: self.move(1))
        self.delete_button = ttk.Button(review, text="Delete", width=6, command=self.delete_question)
        for button in (self.edit_button, self.resolve_button, self.up_button,
                       self.down_button, self.delete_button):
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
        self.questions.delete(*self.questions.get_children())
        count = sum(not item.resolved for item in chapter.questions)
        self.list_title.configure(text=f"{count} open")
        for item in self.visible_questions(chapter):
            prefix = f"{item.identifier} · Resolved" if item.resolved else item.identifier
            preview = " ".join(item.text.split())
            self.questions.insert("", "end", iid=str(item.number), text=f"{prefix} · {preview}",
                                  tags=("resolved",) if item.resolved else ())
        key = str(selection) if selection is not None else next(iter(old_selection), "")
        if self.questions.exists(key) and key:
            self.questions.selection_set(key)
            self.questions.see(key)
        for button in (self.preview_button, self.copy_button):
            button.state(["!disabled" if count else "disabled"])
        self.update_actions()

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
        if self.editing is not None:
            self.feedback.set("Save or cancel the current edit before switching chapters.")
            self.refresh()
            return
        index = self.chapter_picker.current()
        if index >= 0:
            self.change(lambda queue, _: setattr(queue, "active_id", queue.chapters[index].id))
            self.questions.selection_remove(*self.questions.selection())
            self.update_actions()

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
        if self.editing is not None:
            self.feedback.set("Save or cancel the current edit before creating a chapter.")
            return
        name = self.chapter_name_dialog("New chapter")
        if name and self.change(lambda queue, _: queue.create(name)):
            self.question_text.focus_set()

    def rename_chapter(self):
        name = self.chapter_name_dialog("Rename chapter", self.chapter.name)
        if name:
            self.change(lambda _, chapter: setattr(chapter, "name", name))

    def selected_number(self):
        selection = self.questions.selection()
        return int(selection[0]) if selection else None

    def visible_questions(self, chapter):
        return [item for item in chapter.questions if self.show_resolved.get() or not item.resolved]

    def update_actions(self, _event=None):
        number = self.selected_number()
        visible = self.visible_questions(self.chapter)
        index = next((i for i, item in enumerate(visible) if item.number == number), -1)
        item = visible[index] if index >= 0 else None
        self.resolve_button.configure(text="Reopen" if item and item.resolved else "Resolve")
        for button, enabled in ((self.edit_button, item), (self.resolve_button, item),
                                (self.delete_button, item is not None and not item.resolved),
                                (self.up_button, index > 0),
                                (self.down_button, 0 <= index < len(visible) - 1)):
            button.state(["!disabled" if enabled else "disabled"])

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
            self.reset_form()
            self.feedback.set(f"Saved Q{number} in {self.chapter.name}.")
        return "break"

    def reset_form(self):
        self.editing = None
        for field in (self.question_text, self.context_text):
            field.delete("1.0", "end")
            field.edit_reset()
        self.save_button.configure(text="Add question")
        self.cancel_button.pack_forget()
        self.feedback.set("")
        self.question_text.focus_set()

    def edit_question(self, _event=None):
        number = self.selected_number()
        if number is None or number == self.editing:
            return "break"
        if any(field.get("1.0", "end-1c").strip() for field in (self.question_text, self.context_text)):
            self.feedback.set("Save or clear the current form before editing another question.")
            return "break"
        item = next(item for item in self.chapter.questions if item.number == number)
        self.reset_form()
        self.editing = number
        self.question_text.insert("1.0", item.text)
        self.context_text.insert("1.0", item.context)
        self.save_button.configure(text=f"Save Q{number}")
        self.cancel_button.pack(side="left", padx=(5, 0))
        return "break"

    def toggle_resolved(self):
        number = self.selected_number()

        def toggle(_, chapter):
            item = next(item for item in chapter.questions if item.number == number)
            item.resolved = not item.resolved

        if number is not None:
            self.change(toggle, number)

    def move(self, direction):
        number = self.selected_number()

        def reorder(_, chapter):
            visible = self.visible_questions(chapter)
            index = next(i for i, item in enumerate(visible) if item.number == number)
            target = index + direction
            if 0 <= target < len(visible):
                first = chapter.questions.index(visible[index])
                second = chapter.questions.index(visible[target])
                chapter.questions[first], chapter.questions[second] = chapter.questions[second], chapter.questions[first]

        if number is not None:
            self.change(reorder, number)

    def delete_question(self):
        number = self.selected_number()
        item = next((item for item in self.chapter.questions if item.number == number), None)
        if item is None or item.resolved:
            return
        if not messagebox.askyesno("Delete question", f"Delete {item.identifier}?", parent=self):
            return
        if self.change(lambda _, chapter: chapter.delete_open(number)) and self.editing == number:
            self.reset_form()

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
