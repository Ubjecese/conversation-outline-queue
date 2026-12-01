"""Heading classification and an in-memory outline independent of Windows."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
import re
from typing import NamedTuple

QUESTION_LABELS = {"you said", "你说", "你說", "您说"}
ANSWER_LABELS = {"chatgpt said", "chatgpt 说", "chatgpt 說"}
INTERFACE_HEADINGS = QUESTION_LABELS | ANSWER_LABELS | {
    "latest response", "open file", "chat history", "get responses tailored to you",
    "最新回复", "打开文件",
}
READOUT = re.compile(
    r"[+−-]?(?:\d[\d,.]*|\.\d+)\s*"
    r"(?:%|[kmgt]i?b|bytes?|[kmgt]?hz|[µμunm]?s|rpm|[mµμ]?a|[mµμ]?v)?",
    re.IGNORECASE,
)
TURN_NUMBER = re.compile(r"conversation-turn-(\d+)$", re.IGNORECASE)


def turn_number(anchor):
    match = TURN_NUMBER.fullmatch(anchor.message) if anchor else None
    return int(match[1]) if match else None


def normalized_label(name):
    return name.casefold().rstrip(":： ").strip()


def is_section(level, name):
    label = normalized_label(name)
    return (1 <= level <= 9 and bool(label)
            and label not in INTERFACE_HEADINGS and not READOUT.fullmatch(label))


@dataclass(frozen=True)
class Heading:
    runtime_id: tuple
    level: int
    name: str
    message: str = ""
    offset: float | None = None

    @property
    def signature(self):
        return self.level, self.name, self.message


def outline_parents(rows):
    stack = []
    last_message = ""
    for key, level, _, message in rows:
        if message and message != last_message:
            stack.clear()
            last_message = message
        while stack and stack[-1][1] >= level:
            stack.pop()
        yield key, stack[-1][0] if stack else ""
        stack.append((key, level))


class HeadingCache:
    def __init__(self):
        self.next_key = 1
        self.clear()

    def clear(self):
        self.identity = None
        self.entries = {}
        self.order = []
        self.live = {}
        self.previous_scroll = None

    def update(self, identity, headings, scroll=None):
        if identity and self.identity and self.identity != identity:
            self.clear()
        if identity:
            self.identity = identity

        old_runtime = {(row.runtime_id, row.signature): key
                       for key, row in self.entries.items()}
        by_signature = defaultdict(list)
        for key, row in self.entries.items():
            by_signature[row.signature].append(key)

        # Reserve existing runtime matches before considering remounted elements.
        matches = [old_runtime.get((row.runtime_id, row.signature)) for row in headings]
        used = set(matches) - {None}
        observed_counts = Counter(row.signature for row in headings)
        for index, row in enumerate(headings):
            if matches[index] is not None:
                continue
            options = [key for key in by_signature[row.signature] if key not in used]
            by_distance = []
            if row.offset is not None:
                by_distance = sorted(
                    (abs(row.offset - self.entries[key].offset), key)
                    for key in options if self.entries[key].offset is not None
                )
            # Positions disambiguate repeated titles when the provider supplies bounds.
            if by_distance and by_distance[0][0] <= 180 and (
                len(by_distance) == 1 or by_distance[1][0] - by_distance[0][0] > 40
            ):
                key = by_distance[0][1]
            elif len(options) == 1 and observed_counts[row.signature] == 1 and (
                row.message or not by_distance
            ):
                key = options[0]
            else:
                continue
            matches[index] = key
            used.add(key)

        moving_up = (scroll is not None and self.previous_scroll is not None
                     and scroll < self.previous_scroll)
        if scroll is not None:
            self.previous_scroll = scroll
        if None in matches:
            # Use the current scan's document order between known anchors.
            previous_key = None
            for index, key in enumerate(matches):
                if key is None:
                    row = headings[index]
                    next_key = next((item for item in matches[index + 1:] if item), None)
                    if next_key is not None:
                        insertion = self.order.index(next_key)
                    elif previous_key is not None:
                        insertion = self.order.index(previous_key) + 1
                        # Keep previously seen intervening headings ahead of a later
                        # heading when position information can place it more precisely.
                        if row.offset is not None:
                            while insertion < len(self.order):
                                offset = self.entries[self.order[insertion]].offset
                                if offset is None or offset > row.offset:
                                    break
                                insertion += 1
                    else:
                        insertion = 0 if moving_up else len(self.order)
                        if row.offset is not None:
                            for index_in_cache, old_key in enumerate(self.order):
                                old_offset = self.entries[old_key].offset
                                if old_offset is None:
                                    continue
                                insertion = index_in_cache + 1
                                if old_offset > row.offset:
                                    insertion = index_in_cache
                                    break
                    key = str(self.next_key)
                    self.next_key += 1
                    self.order.insert(insertion, key)
                    self.entries[key] = row
                    matches[index] = key
                previous_key = key

        for key, row in zip(matches, headings):
            old = self.entries[key]
            if row.offset is None and old.offset is not None:
                row = Heading(row.runtime_id, row.level, row.name, row.message, old.offset)
            self.entries[key] = row
        self.live = dict(zip(matches, (row.runtime_id for row in headings)))

    def rows(self):
        return [(key, row.level, row.name, row.message, key in self.live)
                for key in self.order for row in (self.entries[key],)]


def scroll_percent(offset, viewport_height, view_size):
    if viewport_height <= 0 or not 0 < view_size < 100:
        return None
    scroll_range = viewport_height * (100 / view_size - 1)
    return max(0, min(100, 100 * offset / scroll_range))


@dataclass
class Message:
    role: str
    anchor: Heading
    sections: list = field(default_factory=list)
    visible_at: float | None = None
    stopped: bool = False


@dataclass
class Block:
    key: str
    question: Heading | None = None
    answer: Heading | None = None
    sections: HeadingCache = field(default_factory=HeadingCache)
    stopped: bool = False

    @property
    def offset(self):
        for anchor in (self.question, self.answer):
            if anchor is not None and anchor.offset is not None:
                return anchor.offset
        return None


class OutlineRow(NamedTuple):
    key: str
    parent: str
    label: str
    available: bool
    active: bool = False
    status: str = ""
    identifier: str = ""


class ConversationOutline:
    def __init__(self):
        self.next_key = 1
        self.clear()

    def clear(self):
        self.identity = None
        self.blocks = {}
        self.order = []
        self.previous_scroll = None
        self.unload()

    def unload(self):
        self.live = {}
        self.loaded_answers = set()
        self.active = None
        self.is_generating = False
        self.generating_key = None
        for block in self.blocks.values():
            block.sections.live.clear()

    def match(self, message, used, allow_title=False):
        anchor = message.anchor
        slot = "question" if message.role == "question" else "answer"
        if anchor.message:
            for block in self.blocks.values():
                previous = getattr(block, slot)
                if block.key not in used and previous and previous.message == anchor.message:
                    return block
        nearby = []
        titles = []
        for block in self.blocks.values():
            previous = getattr(block, slot)
            if block.key in used or not previous or (anchor.message and previous.message):
                continue
            if previous.runtime_id == anchor.runtime_id:
                return block
            if allow_title and anchor.name and anchor.name == previous.name:
                titles.append(block)
            if slot == "question" and anchor.offset is not None and previous.offset is not None:
                distance = abs(previous.offset - anchor.offset)
                same_title = anchor.name and anchor.name == previous.name
                recovering_title = anchor.name and not previous.name
                if (same_title and distance <= 100) or (recovering_title and distance <= 24):
                    nearby.append((distance, block))
        if len(nearby) == 1:
            return nearby[0][1]
        if len(titles) == 1:
            return titles[0]
        if slot == "answer":
            candidates = []
            for block in self.blocks.values():
                if block.key in used or not block.answer or (anchor.message and block.answer.message):
                    continue
                cached = block.sections.entries.values()
                if any(section.runtime_id == old.runtime_id or
                       (section.level == old.level and section.name == old.name
                        and section.offset is not None and old.offset is not None
                        and abs(section.offset - old.offset) <= 40)
                       for section in message.sections for old in cached):
                    candidates.append(block)
            if len(candidates) == 1:
                return candidates[0]
        return None

    def update(self, identity, messages, scroll=None, *, generating=False):
        if self.identity != identity:
            self.clear()
        self.identity = identity
        previous_generating = self.generating_key
        self.unload()
        unique = {}
        for message in messages:
            anchor = message.anchor
            key = (message.role, anchor.message or anchor.runtime_id)
            existing = unique.get(key)
            if existing is None:
                unique[key] = message
            else:
                known_sections = {section.runtime_id for section in existing.sections}
                prefer_incoming = (anchor.name and not existing.anchor.name) or (
                    anchor.offset is not None and existing.anchor.offset is None
                )
                unique[key] = replace(
                    existing,
                    anchor=anchor if prefer_incoming else existing.anchor,
                    sections=existing.sections + [row for row in message.sections
                                                  if row.runtime_id not in known_sections],
                    stopped=existing.stopped or message.stopped,
                )
        messages = list(unique.values())
        question_titles = Counter(message.anchor.name for message in messages if message.role == "question")

        pairs = []
        for message in messages:
            if message.role == "question":
                pairs.append([message, None])
            elif pairs and pairs[-1][1] is None and self.neighboring_turns(pairs[-1][0], message):
                pairs[-1][1] = message
            else:
                pairs.append([None, message])

        matched = []
        used = set()
        visible = []
        for question, answer in pairs:
            by_question = self.match(question, used, question_titles[question.anchor.name] == 1) if question else None
            by_answer = self.match(answer, used) if answer else None
            if question is None and answer.stopped and by_answer is None:
                # A stopped reply may be the first evidence of an answer after
                # its question has scrolled out of the accessibility tree.
                number = turn_number(answer.anchor)
                if number is not None:
                    by_answer = next((block for block in self.blocks.values()
                                      if block.key not in used and block.answer is None
                                      and turn_number(block.question) == number - 1), None)
            if question and by_question is None and by_answer and by_answer.question:
                # A known answer can follow a different question in a partial scan.
                # Only attach a replacement question if it agrees with the cached one.
                previous = by_answer.question
                incoming = question.anchor
                same_id = incoming.message and incoming.message == previous.message
                conflicting_ids = incoming.message and previous.message and not same_id
                same_title = incoming.name and incoming.name == previous.name
                if not conflicting_ids and (same_id or same_title):
                    by_question = by_answer
                else:
                    block = Block(str(self.next_key))
                    self.next_key += 1
                    self.blocks[block.key] = block
                    matched.append(block.key)
                    used.add(block.key)
                    self.record(block, question, None, scroll, visible)
                    question = None
            if by_question and by_question.answer and answer and by_answer is None:
                previous = by_question.answer
                incoming = answer.anchor
                if not (previous.message and incoming.message):
                    if self.adjacent_answer(question, answer, previous):
                        by_answer = by_question
            if by_question and by_question.answer and answer and by_question is not by_answer:
                # An unloaded question can disappear between two mounted messages.
                # Never replace an established answer based on adjacency alone.
                matched.append(by_question.key)
                used.add(by_question.key)
                self.record(by_question, question, None, scroll, visible)
                question = None
                by_question = None
            if by_question and by_answer and by_question is not by_answer:
                if by_answer.question is None and by_answer.key not in used:
                    by_question.answer = by_answer.answer
                    by_question.sections = by_answer.sections
                    by_question.stopped |= by_answer.stopped
                    if by_answer.key in self.order:
                        self.order.remove(by_answer.key)
                    del self.blocks[by_answer.key]
                else:
                    # Both already belong to different exchanges. The scan can be partial.
                    if by_question.key not in used:
                        matched.append(by_question.key)
                        used.add(by_question.key)
                        self.record(by_question, question, None, scroll, visible)
                    question = None
                    by_question = None
            block = by_question or by_answer
            if block is None:
                block = Block(str(self.next_key))
                self.next_key += 1
                self.blocks[block.key] = block
            if block.key in used:
                continue
            used.add(block.key)
            matched.append(block.key)
            self.record(block, question, answer, scroll, visible)

        self.place_blocks(matched, scroll)
        self.is_generating = generating
        if generating:
            self.generating_key = self.latest_question()
            if self.generating_key is None and previous_generating in self.blocks:
                self.generating_key = previous_generating
        visible = [item for item in visible if self.blocks[item[1]].question]
        if visible:
            self.active = min(visible, key=lambda item: item[0])[1]
        else:
            self.active = next((key for key in matched if self.blocks[key].question), None)

    @staticmethod
    def neighboring_turns(question, answer):
        question_number = turn_number(question.anchor)
        answer_number = turn_number(answer.anchor)
        return question_number is None or answer_number is None or answer_number == question_number + 1

    @staticmethod
    def adjacent_answer(question, answer, previous):
        offset = answer.anchor.offset
        if turn_number(question.anchor) is not None and turn_number(answer.anchor) is not None:
            return True
        return (offset is not None and previous.offset is not None
                and abs(offset - previous.offset) <= 120)

    def place_blocks(self, matched, scroll):
        observed = set(matched)
        known = iter(key for key in matched if key in self.order)
        self.order = [next(known) if key in observed else key for key in self.order]
        moving_up = scroll is not None and self.previous_scroll is not None and scroll < self.previous_scroll
        if scroll is not None:
            self.previous_scroll = scroll
        for index, key in enumerate(matched):
            if key in self.order:
                continue
            next_key = next((item for item in matched[index + 1:] if item in self.order), None)
            limit = self.order.index(next_key) if next_key else len(self.order)
            insertion = self.order.index(matched[index - 1]) + 1 if index else 0
            offset = self.blocks[key].offset
            while insertion < limit:
                other = self.blocks[self.order[insertion]].offset
                if offset is not None and other is not None and other > offset:
                    break
                if not index and not next_key and moving_up and (offset is None or other is None):
                    break
                insertion += 1
            self.order.insert(insertion, key)
        numbered = [key for key in self.order if turn_number(self.blocks[key].question) is not None]
        if numbered:
            numbered_keys = set(numbered)
            ordered = iter(sorted(numbered, key=lambda key: turn_number(self.blocks[key].question)))
            self.order = [next(ordered) if key in numbered_keys else key for key in self.order]

    def record(self, block, question, answer, scroll, visible):
        previous_answer = block.answer
        for message, slot in ((question, "question"), (answer, "answer")):
            if message is None:
                continue
            block.stopped |= message.stopped
            anchor = message.anchor
            previous = getattr(block, slot)
            if previous and (anchor.offset is None or not anchor.name or not anchor.message):
                anchor = Heading(anchor.runtime_id, 0, anchor.name or previous.name,
                                 anchor.message or previous.message,
                                 previous.offset if anchor.offset is None else anchor.offset)
            setattr(block, slot, anchor)
            if message.visible_at is not None:
                visible.append((message.visible_at, block.key))
        if question or (answer and block.question is None):
            self.live[block.key] = (question or answer).anchor.runtime_id
        if answer:
            self.loaded_answers.add(block.key)
            anchor = answer.anchor
            if (previous_answer and anchor.message and anchor.message == previous_answer.message
                    and anchor.offset is not None and previous_answer.offset is not None):
                shift = anchor.offset - previous_answer.offset
                if shift:
                    for key, section in block.sections.entries.items():
                        if section.offset is not None:
                            block.sections.entries[key] = replace(section, offset=section.offset + shift)
            sections = [replace(row, message="") for row in answer.sections]
            block.sections.update(None, sections, scroll)
            self.live.update((f"{block.key}/{key}", runtime_id)
                             for key, runtime_id in block.sections.live.items())

    def anchor(self, key):
        block_key, separator, section_key = key.partition("/")
        block = self.blocks.get(block_key)
        if block is None:
            return None
        if separator:
            return block.sections.entries.get(section_key)
        return block.question or block.answer

    def mark_latest_stopped(self, previous_identity, previous_generating=None):
        if previous_identity is None or self.identity != previous_identity:
            return
        key = self.latest_question() or previous_generating
        if key in self.blocks:
            self.blocks[key].stopped = True
        self.is_generating = False
        self.generating_key = None

    def latest_question(self):
        for key in reversed(self.order):
            if self.blocks[key].question:
                if key in self.live or key in self.loaded_answers:
                    return key
                break
        return None

    def rows(self):
        rows = []
        questions = (key for key in self.order if self.blocks[key].question)
        for number, key in enumerate(questions, 1):
            block = self.blocks[key]
            name = block.question.name or "Question text unavailable"
            available = key in self.live or key in self.loaded_answers
            status = "Stopped" if block.stopped else ""
            if not status:
                if key == self.generating_key:
                    status = "Generating…"
                elif block.answer is None:
                    status = "No answer seen"
            label = f"{status} · {name}" if status else name
            rows.append(OutlineRow(key, "", label, available, key == self.active, status, f"Q{number}"))
            section_rows = block.sections.rows()
            if not section_rows:
                detail = "No headings detected in this reply." if block.answer else "No answer detected yet."
                if status == "Generating…":
                    detail = "Headings will appear as they’re detected."
                elif block.stopped:
                    detail = "Stopped before any headings were detected."
                rows.append(OutlineRow(f"{key}/detail", key, detail, available))
            parents = dict(outline_parents(row[:4] for row in section_rows))
            for section, level, name, _, loaded in section_rows:
                parent = parents[section]
                rows.append(OutlineRow(f"{key}/{section}", f"{key}/{parent}" if parent else key,
                                       f"H{level}  {name}", loaded))
        return rows
