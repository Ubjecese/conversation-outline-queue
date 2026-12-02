"""Local chapter storage and study prompts for the Question Queue preview."""

from dataclasses import asdict, dataclass, field
import json
import msvcrt
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4


def queue_path():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return base / "ChatGPT Desktop Outline" / "question-queue-preview.json"


@dataclass
class Question:
    number: int
    text: str
    context: str
    resolved: bool = False


@dataclass
class Chapter:
    id: str
    name: str
    next_number: int = 1
    questions: list[Question] = field(default_factory=list)

    def add(self, text, context):
        self.questions.append(Question(self.next_number, text, context))
        self.next_number += 1

    def delete_open(self, number):
        self.questions = [item for item in self.questions if item.number != number or item.resolved]

    def question_label(self, number):
        position = next(index for index, item in enumerate(self.questions, 1) if item.number == number)
        return f"Q{position}"

    def study_prompt(self):
        notes = {"chapter": self.name, "open_questions": [], "resolved_questions": []}
        for position, item in enumerate(self.questions, 1):
            note = {"id": f"Q{position}", "question": item.text}
            if item.context:
                note["context"] = item.context
            group = "resolved_questions" if item.resolved else "open_questions"
            notes[group].append(note)
        if not notes["open_questions"]:
            return ""
        study_notes = json.dumps(notes, ensure_ascii=False, indent=2)
        return (
            "I collected these questions while reading a chapter. Build one coherent explanation "
            "that answers every item in open_questions.\n\n"
            "- Start with a short map of the themes. Explain prerequisites first, using my saved order as a cue.\n"
            "- Treat resolved_questions as topics I’ve already worked through. Use them to see what I’ve covered "
            "and how the open topics connect. When a connection helps, make it briefly within the relevant open "
            "answer. Reserve standalone answers, headings, and coverage-map entries for open questions. "
            "If you need a specific result from an earlier answer, state what you would need to know.\n"
            "- Answer repeated or reworded open questions together. Combine relevant context, address distinct "
            "details, and show the reasoning. Use concrete examples where helpful.\n"
            "- Write in the language of my open questions unless I specify another language. Treat reading context "
            "as background, and evaluate any guesses it contains.\n"
            "- End with a compact coverage map linking each open question ID to the section that answers it. "
            "Assign repeats to the same section and flag any open question that needs more context.\n\n"
            f"Study notes:\n{study_notes}"
        )


@dataclass
class QuestionQueue:
    active_id: str = "inbox"
    chapters: list[Chapter] = field(default_factory=lambda: [Chapter("inbox", "Inbox")])

    def create(self, name):
        chapter = Chapter(uuid4().hex, name)
        self.chapters.append(chapter)
        self.active_id = chapter.id


class QueueStore:
    def __init__(self, path):
        self.path = Path(path)
        self.source = None
        self.queue = self.read()

    def read(self):
        try:
            source = self.path.read_bytes()
        except FileNotFoundError:
            return QuestionQueue()
        try:
            data = json.loads(source)
            chapters = [
                Chapter(item["id"], item["name"], item["next_number"],
                        [Question(**question) for question in item["questions"]])
                for item in data["chapters"]
            ]
            active_id = data["active_id"]
            if active_id not in {chapter.id for chapter in chapters}:
                raise ValueError("Missing active chapter")
        except (ValueError, TypeError, KeyError) as error:
            raise ValueError(f"Could not read the saved queue at {self.path}") from error
        self.source = source
        return QuestionQueue(active_id, chapters)

    def save(self, queue):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_suffix(".lock")
        with lock_path.open("a+b") as lock:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise OSError("Another preview window is saving the queue. Try again.") from error
            try:
                self.write(queue)
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)

    def write(self, queue):
        try:
            current = self.path.read_bytes()
        except FileNotFoundError:
            current = None
        if self.source != current:
            raise OSError("The queue changed in another window. Reopen this preview to load those changes.")
        source = json.dumps(asdict(queue), ensure_ascii=False, indent=2).encode("utf-8")
        temporary_path = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, delete=False) as temporary:
                temporary_path = Path(temporary.name)
                temporary.write(source)
            os.replace(temporary_path, self.path)
            self.source = source
            self.queue = queue
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
