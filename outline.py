"""A local Windows companion pane for accessibility headings."""
import argparse
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
import re
import struct
from queue import Empty, Queue
import sys
from threading import Event, Thread
import time
import tkinter as tk
from tkinter import font, messagebox, ttk
import zlib

from outline_model import (
    ANSWER_LABELS, QUESTION_LABELS, ConversationOutline, Heading, Message,
    is_section, normalized_label, scroll_percent,
)

APP_VERSION = "0.1.1"

# Windows UI Automation identifiers, defined in UIAutomationClient.h.
HEADING_LEVEL_PROPERTY = 30173
HEADING_LEVEL_NONE = 80050
SCROLL_PATTERN = 10004
SCROLL_ITEM_PATTERN = 10017
CONTROL_TYPE_PROPERTY = 30003
NAME_PROPERTY = 30005
DOCUMENT_CONTROL = 50030
TEXT_PATTERN = 10014
VALUE_PROPERTY = 30045
TAB_ITEM_CONTROL = 50019
IS_SELECTED_PROPERTY = 30079
TEXT_CHILD_PATTERN = 10029
DESCENDANTS = 4
IDLE_REFRESH_SECONDS = 0.65
GENERATING_REFRESH_SECONDS = 0.2
PAUSED_REFRESH_SECONDS = 2
IGNORE_CASE = 1
IS_ENABLED_PROPERTY = 30010
IS_OFFSCREEN_PROPERTY = 30022
INVOKED_EVENT = 20009
BUTTON_CONTROL = 50000
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
PM_REMOVE = 0x0001
QUEUE_HOTKEY_ID = 1


MESSAGE_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
TURN_ID = re.compile(r"conversation-turn-[\w-]+", re.IGNORECASE)
EXCLUDED_ROLES = {"dialog", "alertdialog", "navigation", "complementary", "menu", "iframe", "toolbar"}
CONVERSATION_LABELS = ("Conversation", "对话", "聊天记录")
CONVERSATION_LABELS_LOWER = {label.casefold() for label in CONVERSATION_LABELS}
TOP_MARGIN = 12
QUESTION_PREVIEW_LIMIT = 120
QUESTION_CONTENT_ROLES = {"blockquote", "code", "heading", "paragraph", "statictext", "text"}
QUESTION_CONTENT_CONTROLS = {50004, 50020}  # Edit and Text
QUESTION_CONTENT_EXCLUDED = EXCLUDED_ROLES | {"button", "checkbox", "menuitem", "switch", "tooltip"}
QUESTION_CONTROLS_EXCLUDED = {50000, 50002, 50011, 50014, 50031}
SPEAKER_PREFIX = re.compile(r"^([^:：]+)[:：]\s*(.*)$")
STOPPED_NOTICES = (
    "Response stopped", "Response stopped.", "Generation stopped", "Generation stopped.",
    "You stopped this response", "You stopped this response.",
    "Response interrupted", "Response interrupted.",
    "Generation interrupted", "Generation interrupted.",
    "已停止生成", "已停止回复", "已停止回覆",
)
STOPPED_LABELS = {name.casefold().rstrip(".。") for name in STOPPED_NOTICES}
STOP_BUTTON_LABELS = {
    "stop generating", "stop generation", "stop response", "stop streaming",
    "停止生成", "停止回复", "停止回覆",
}


def speaker(name):
    match = SPEAKER_PREFIX.fullmatch(name)
    label = normalized_label(match[1] if match else name)
    if label in QUESTION_LABELS:
        return "question", match[2] if match else ""
    if label in ANSWER_LABELS:
        return "answer", ""
    return "", ""


def question_preview(text):
    text = " ".join(text.split())
    if len(text) <= QUESTION_PREVIEW_LIMIT:
        return text
    return text[:QUESTION_PREVIEW_LIMIT - 1].rstrip() + "…"


def enable_high_dpi():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    # System DPI awareness keeps Tk 8.6 sharp on the primary monitor.
    set_dpi = user32.SetProcessDpiAwarenessContext
    set_dpi.argtypes = (ctypes.c_void_p,)
    set_dpi.restype = wintypes.BOOL
    set_dpi(ctypes.c_void_p(-2))


class Windows:
    def __init__(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.foreground = user32.GetForegroundWindow
        self.foreground.argtypes = ()
        self.foreground.restype = wintypes.HWND
        self.get_pid = user32.GetWindowThreadProcessId
        self.get_pid.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.get_pid.restype = wintypes.DWORD
        self.is_minimized = user32.IsIconic
        self.is_minimized.argtypes = (wintypes.HWND,)
        self.is_minimized.restype = wintypes.BOOL

    def pid(self, hwnd):
        pid = wintypes.DWORD()
        self.get_pid(hwnd, ctypes.byref(pid))
        return pid.value


class Viewport:
    def __init__(self, element, pattern):
        self.element, self.pattern = element, pattern

    def measure(self):
        rectangle = self.element.CurrentBoundingRectangle
        height = rectangle.bottom - rectangle.top
        size = self.pattern.CurrentVerticalViewSize
        percent = self.pattern.CurrentVerticalScrollPercent
        if height <= 0 or not 0 < size < 100 or not 0 <= percent <= 100:
            return None
        origin = percent / 100 * height * (100 / size - 1)
        return rectangle.top, height, size, percent, origin

    def reveal_offset(self, offset):
        measured = self.measure()
        if measured is None:
            return False
        _, height, size, _, _ = measured
        percent = scroll_percent(offset - TOP_MARGIN, height, size)
        self.pattern.SetScrollPercent(-1, percent)
        return True


@dataclass
class Ancestor:
    element: object
    key: tuple
    role: str
    name: str
    identifier: str
    control: int
    viewport: Viewport | None

    @property
    def is_turn(self):
        return self.role == "article" or TURN_ID.fullmatch(self.identifier)


class HeadingReader:
    def __init__(self, client, com_error):
        self.com_error = com_error
        self.api = client.GetModule("UIAutomationCore.dll")
        self.automation = client.CreateObject(
            self.api.CUIAutomation, interface=self.api.IUIAutomation
        )
        condition = self.automation.CreatePropertyCondition
        conditions = [condition(HEADING_LEVEL_PROPERTY, HEADING_LEVEL_NONE + level)
                      for level in range(1, 10)]
        self.condition = conditions[0]
        for alternative in conditions[1:]:
            self.condition = self.automation.CreateOrCondition(self.condition, alternative)
        for label in ("You said", "ChatGPT said", "你说", "你說", "您说", "ChatGPT 说", "ChatGPT 說"):
            for suffix in ("", ":", "："):
                self.condition = self.automation.CreateOrCondition(
                    self.condition, condition(NAME_PROPERTY, label + suffix)
                )
        for label in STOPPED_NOTICES:
            self.condition = self.automation.CreateOrCondition(
                self.condition, condition(NAME_PROPERTY, label)
            )
        stop_labels = iter(sorted(STOP_BUTTON_LABELS))
        stop_name = self.automation.CreatePropertyConditionEx
        names = stop_name(NAME_PROPERTY, next(stop_labels), IGNORE_CASE)
        for label in stop_labels:
            names = self.automation.CreateOrCondition(
                names, stop_name(NAME_PROPERTY, label, IGNORE_CASE)
            )
        self.generating_condition = names
        for property_id, value in ((CONTROL_TYPE_PROPERTY, BUTTON_CONTROL),
                                   (IS_ENABLED_PROPERTY, True), (IS_OFFSCREEN_PROPERTY, False)):
            self.generating_condition = self.automation.CreateAndCondition(
                self.generating_condition, condition(property_id, value)
            )
        self.document_condition = condition(CONTROL_TYPE_PROPERTY, DOCUMENT_CONTROL)
        self.transcript_condition = condition(NAME_PROPERTY, CONVERSATION_LABELS[0])
        for label in CONVERSATION_LABELS[1:]:
            self.transcript_condition = self.automation.CreateOrCondition(
                self.transcript_condition, condition(NAME_PROPERTY, label)
            )
        self.selected_tab_condition = self.automation.CreateAndCondition(
            condition(CONTROL_TYPE_PROPERTY, TAB_ITEM_CONTROL),
            condition(IS_SELECTED_PROPERTY, True),
        )

    def identity(self, root):
        title, url, tab = root.CurrentName or "", "", ""
        document = root.FindFirst(DESCENDANTS, self.document_condition)
        if document:
            value = document.GetCurrentPropertyValue(VALUE_PROPERTY)
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                url = value.split("#", 1)[0].split("?", 1)[0]
            title = document.CurrentName or title
        selected = root.FindFirst(DESCENDANTS, self.selected_tab_condition)
        if selected:
            tab = selected.CurrentAutomationId or selected.CurrentName or ""
        return (url or title, tab, root.CurrentName or "")

    def watch_stop_button(self, hwnd, com_object, callback):
        api = self.api
        com_error = self.com_error

        class StopHandler(com_object):
            _com_interfaces_ = [api.IUIAutomationEventHandler]

            def HandleAutomationEvent(self, sender, event_id):
                try:
                    name = normalized_label(sender.CachedName or "")
                    if sender.CachedControlType == BUTTON_CONTROL and name in STOP_BUTTON_LABELS:
                        callback()
                except (com_error, OSError):
                    pass
                return 0

        root = self.automation.ElementFromHandle(hwnd)
        request = self.automation.CreateCacheRequest()
        request.AddProperty(NAME_PROPERTY)
        request.AddProperty(CONTROL_TYPE_PROPERTY)
        handler = StopHandler()
        self.automation.AddAutomationEventHandler(
            INVOKED_EVENT, root, DESCENDANTS, request, handler
        )
        return root, handler

    def ancestors(self, element, root_id, memo):
        parent = self.automation.RawViewWalker.GetParentElement(element)
        chain = []
        tail = ()
        while parent and len(chain) < 64:
            key = tuple(parent.GetRuntimeId() or ())
            if not key or key == root_id:
                break
            if key in memo:
                tail = memo[key]
                break
            role = (parent.CurrentAriaRole or "").casefold()
            name = (parent.CurrentName or "").strip().casefold()
            identifier = parent.CurrentAutomationId or ""
            control = parent.CurrentControlType
            viewport = None
            try:
                pattern = parent.GetCurrentPattern(SCROLL_PATTERN)
                if pattern:
                    scrolling = pattern.QueryInterface(self.api.IUIAutomationScrollPattern)
                    if scrolling.CurrentVerticallyScrollable:
                        viewport = Viewport(parent, scrolling)
            except self.com_error:
                pass
            chain.append((key, Ancestor(parent, key, role, name, identifier, control, viewport)))
            parent = self.automation.RawViewWalker.GetParentElement(parent)

        for key, information in reversed(chain):
            tail = (information,) + tail
            memo[key] = tail
        return tail

    def question_text(self, marker, turn, inline):
        if inline:
            return question_preview(inline), marker
        walker = self.automation.RawViewWalker
        marker_key = tuple(marker.GetRuntimeId() or ())
        parts = []
        content_anchor = None
        # The provider may flatten the marker and prompt into sibling nodes.
        element = walker.GetFirstChildElement(turn.element) if turn else walker.GetNextSiblingElement(marker)
        if not turn and not element:
            parent = walker.GetParentElement(marker)
            if parent and ((parent.CurrentAriaRole or "").casefold() == "heading"
                           or speaker(parent.CurrentName or "")[0] == "question"):
                element = walker.GetNextSiblingElement(parent)
        parents = []
        for _ in range(120):
            if not element:
                break
            role = (element.CurrentAriaRole or "").casefold()
            control = element.CurrentControlType
            name = " ".join((element.CurrentName or "").split())
            marker_role, preview = speaker(name)
            key = tuple(element.GetRuntimeId() or ())
            if marker_role == "answer" or (marker_role == "question" and (parts or not turn)):
                break
            if marker_role == "question" and preview:
                return question_preview(preview), element
            if role in {"article", "log", "main"} or TURN_ID.fullmatch(
                element.CurrentAutomationId or ""
            ):
                break
            if not turn and role == "heading":
                break

            if (key != marker_key and not marker_role and role not in QUESTION_CONTENT_EXCLUDED
                    and control not in QUESTION_CONTROLS_EXCLUDED):
                child = walker.GetFirstChildElement(element)
                text = name if role in QUESTION_CONTENT_ROLES or control in QUESTION_CONTENT_CONTROLS else ""
                if not text and not child and turn and role in {"generic", "group"}:
                    text = name
                if not text and not child and control == 50004:
                    value = element.GetCurrentPropertyValue(VALUE_PROPERTY)
                    text = value if isinstance(value, str) else ""
                if not text and not child:
                    try:
                        pattern = element.GetCurrentPattern(TEXT_PATTERN)
                        if pattern:
                            provider = pattern.QueryInterface(self.api.IUIAutomationTextPattern)
                            text = provider.DocumentRange.GetText(QUESTION_PREVIEW_LIMIT + 1) or ""
                    except self.com_error:
                        pass
                if text.strip():
                    content_anchor = content_anchor or element
                    parts.append(text)
                    if sum(map(len, parts)) >= QUESTION_PREVIEW_LIMIT:
                        break
                elif child:
                    parents.append(element)
                    element = child
                    continue
            element = walker.GetNextSiblingElement(element)
            while not element and parents:
                element = walker.GetNextSiblingElement(parents.pop())
        return question_preview(" ".join(parts)), content_anchor

    def headings(self, hwnd):
        root = self.automation.ElementFromHandle(hwnd)
        identity = self.identity(root)
        generating = bool(root.FindFirst(DESCENDANTS, self.generating_condition))
        root_id = tuple(root.GetRuntimeId() or ())
        transcript = root.FindFirst(DESCENDANTS, self.transcript_condition)
        source = root
        if transcript and transcript.CurrentAriaRole in {"list", "log", "region", "group", "main"}:
            source = transcript
        collection = source.FindAll(DESCENDANTS, self.condition)
        candidates, memo, seen = [], {}, set()
        for index in range(collection.Length):
            try:
                element = collection.GetElement(index)
                name = " ".join((element.CurrentName or "").split())
                value = element.GetCurrentPropertyValue(HEADING_LEVEL_PROPERTY)
                level = value - HEADING_LEVEL_NONE if isinstance(value, int) else 0
                role, inline = speaker(name)
                if level <= 0 and name.casefold().rstrip(".。") in STOPPED_LABELS:
                    role = "stopped"
                if not role and not is_section(level, name):
                    continue
                key = tuple(element.GetRuntimeId() or ())
                if not key or key in seen:
                    continue
                path = self.ancestors(element, root_id, memo)
                if any(parent.role in EXCLUDED_ROLES for parent in path):
                    continue
                if sum(parent.control == DOCUMENT_CONTROL for parent in path) > 1:
                    continue
                if any(parent.role in {"group", "region"} and
                       parent.name in {"widget", "interactive widget"} for parent in path):
                    continue
                in_chat = any(parent.name in CONVERSATION_LABELS_LOWER for parent in path)
                turn = next((parent for parent in path if TURN_ID.fullmatch(parent.identifier)), None)
                if turn is None:
                    turn = next((parent for parent in path if parent.is_turn), None)
                if turn is None:
                    turn = next((parent for parent in path
                                 if MESSAGE_ID.fullmatch(parent.identifier)), None)
                if turn and TURN_ID.fullmatch(turn.identifier):
                    identifier = turn.identifier
                else:
                    identifier = next((parent.identifier for parent in path
                                       if MESSAGE_ID.fullmatch(parent.identifier)), "")
                viewport = next((parent.viewport for parent in path if parent.viewport), None)
                candidates.append((key, level, name, role, turn, identifier, in_chat, viewport,
                                   element, inline))
                seen.add(key)
            except (self.com_error, OSError):
                continue

        if any(candidate[6] for candidate in candidates):
            candidates = [candidate for candidate in candidates if candidate[6]]
        views = [candidate[7] for candidate in candidates if candidate[7] is not None]
        viewport = max(set(views), key=views.count) if views else None
        measured = viewport.measure() if viewport else None
        messages, elements, scopes = [], {}, {}
        current = current_scope = None
        for key, level, name, role, turn, identifier, in_chat, view, element, inline in candidates:
            try:
                scope = turn.key if turn else identifier
                if role == "stopped":
                    if not scope and not in_chat and source is root:
                        continue
                    notice_role = (element.CurrentAriaRole or "").casefold()
                    notice_scope = scopes.get(scope) if scope else current
                    if notice_role not in {"alert", "status"} and (
                        not scope or (notice_scope and notice_scope.role == "question")
                        or element.CurrentControlType != 50020
                    ):
                        continue
                    if notice_scope is None and scope:
                        anchor, visible = self.position(turn.key, 0, "", identifier,
                                                        turn.element, measured)
                        notice_scope = Message("answer", anchor, visible_at=visible)
                        messages.append(notice_scope)
                        scopes[scope] = notice_scope
                        elements[turn.key] = (turn.element, viewport or view)
                    if notice_scope:
                        notice_scope.stopped = True
                    continue
                if role:
                    anchor_element = turn.element if turn else element
                    anchor_key = turn.key if turn else key
                    title = ""
                    if role == "question":
                        try:
                            title, content = self.question_text(element, turn, inline)
                            if turn is None and content:
                                anchor_element = content
                        except (self.com_error, OSError):
                            pass
                    anchor, visible = self.position(anchor_key, 0, title, identifier,
                                                    anchor_element, measured)
                    if scope and scope in scopes and scopes[scope].role == role:
                        current = scopes[scope]
                        if title and not current.anchor.name:
                            current.anchor = anchor
                    else:
                        current = Message(role, anchor, visible_at=visible)
                        messages.append(current)
                        if scope:
                            scopes[scope] = current
                        elements[anchor_key] = (anchor_element, viewport or view)
                    current_scope = scope
                    continue

                section, visible = self.position(key, level, name, identifier, element, measured)
                if scope:
                    if (scope not in scopes and not current_scope and current
                            and current.role == "answer" and not current.sections):
                        marker = current.anchor
                        current.anchor = Heading(marker.runtime_id, 0, "", identifier, marker.offset)
                        scopes[scope] = current
                    current = scopes.get(scope)
                    current_scope = scope
                if current is None:
                    anchor_element = turn.element if turn else element
                    anchor_key = turn.key if turn else key
                    anchor, visible = self.position(anchor_key, 0, "", identifier,
                                                    anchor_element, measured)
                    current = Message("answer", anchor, visible_at=visible)
                    messages.append(current)
                    if scope:
                        scopes[scope] = current
                    elements[anchor_key] = (anchor_element, viewport or view)
                if current.role == "answer":
                    current.sections.append(section)
                    elements[key] = (element, viewport or view)
                    if visible is not None:
                        current.visible_at = min(visible, current.visible_at) if (
                            current.visible_at is not None
                        ) else visible
            except (self.com_error, OSError):
                # Chromium can unload a node between collection and measurement.
                continue

        percent = measured[3] if measured else None
        return identity, messages, elements, viewport, percent, generating

    @staticmethod
    def position(key, level, name, identifier, element, measured):
        rectangle = element.CurrentBoundingRectangle
        offset, visible = None, None
        if measured and rectangle.bottom > rectangle.top:
            top, height, _, _, origin = measured
            delta = rectangle.top - top
            offset = origin + delta
            if rectangle.bottom > top and delta < height:
                visible = max(0, delta)
        elif not element.CurrentIsOffscreen:
            visible = 0
        return Heading(key, level, name, identifier, offset), visible

    def align(self, element, viewport):
        if viewport is None:
            return None
        for _ in range(2):
            measured = viewport.measure()
            if measured is None:
                return None
            top, height, size, current, origin = measured
            rectangle = element.CurrentBoundingRectangle
            if rectangle.bottom <= rectangle.top:
                return None
            delta = rectangle.top - top - TOP_MARGIN
            if abs(delta) <= 5:
                return "Heading aligned near the top."
            percent = scroll_percent(origin + delta, height, size)
            if abs(percent - current) < 0.01:
                if current in (0, 100):
                    return "Reached the chat's scroll limit."
                break
            viewport.pattern.SetScrollPercent(-1, percent)
            time.sleep(0.10)

        measured = viewport.measure()
        if measured:
            top, height, _, percent, _ = measured
            rectangle = element.CurrentBoundingRectangle
            if rectangle.bottom > rectangle.top:
                if abs(rectangle.top - top - TOP_MARGIN) <= 5:
                    return "Heading aligned near the top."
                if percent in (0, 100) and top <= rectangle.top < top + height:
                    return "Reached the chat's scroll limit."
        return None

    def scroll_to(self, element, viewport):
        try:
            status = self.align(element, viewport)
            if status:
                return status
        except (self.com_error, OSError):
            pass

        # Ask for top alignment even when the target is already onscreen.
        try:
            pattern = element.GetCurrentPattern(TEXT_CHILD_PATTERN)
            if pattern:
                child = pattern.QueryInterface(self.api.IUIAutomationTextChildPattern)
                child.TextRange.ScrollIntoView(True)
                return self.align(element, viewport) or "Requested top alignment from ChatGPT."
        except (self.com_error, OSError):
            pass
        try:
            pattern = element.GetCurrentPattern(SCROLL_ITEM_PATTERN)
            if pattern:
                pattern.QueryInterface(self.api.IUIAutomationScrollItemPattern).ScrollIntoView()
                return self.align(element, viewport) or "ChatGPT provided a reveal-only scroll."
        except (self.com_error, OSError):
            pass
        return None


def read_windows(windows, requests, results, stopped):
    try:
        sys.coinit_flags = 0
        import comtypes
        import comtypes.client

        reader = HeadingReader(comtypes.client, comtypes.COMError)
    except Exception as error:
        results.put(("fatal", str(error)))
        return

    cache = ConversationOutline()
    target = viewport = previous = None
    stop_subscription = None
    stop_token = None
    next_scan = 0
    capture_errors = (comtypes.COMError, OSError, TypeError, ValueError)

    def unwatch_stop():
        nonlocal stop_subscription, stop_token
        if stop_subscription:
            root, handler = stop_subscription
            try:
                reader.automation.RemoveAutomationEventHandler(INVOKED_EVENT, root, handler)
            except capture_errors:
                pass
        stop_subscription = stop_token = None

    def scan(hwnd):
        nonlocal viewport
        identity, messages, elements, current_view, percent, generating = reader.headings(hwnd)
        if cache.identity != identity:
            viewport = None
        viewport = current_view or viewport
        cache.update(identity, messages, percent, generating=generating)
        return elements

    def jump(hwnd, key, elements):
        anchor = cache.anchor(key)
        if anchor is None:
            return "The outline changed. Select an item in the current chat."
        block_key, separator, _ = key.partition("/")
        target = elements.get(cache.live.get(key))
        moved = reader.scroll_to(*target) if target else None
        aligned = bool(moved)
        if not moved and anchor.offset is not None and viewport is not None:
            moved = viewport.reveal_offset(anchor.offset)
        if not moved:
            return "This item has no accessible scroll position. Try Ctrl+F in ChatGPT."
        if separator and target:
            return moved if isinstance(moved, str) else "Scrolled to the saved heading position."
        block = cache.blocks[block_key]
        if not separator and target and aligned and block.answer is None:
            cache.active = block_key
            if block_key == cache.generating_key:
                return "Question found. Reply is generating."
            return "Question found. Reply stopped." if block.stopped else "Question found. No answer seen yet."

        identity = cache.identity
        for _ in range(10):
            if stopped.wait(0.18):
                return ""
            elements = scan(hwnd)
            if cache.identity != identity or cache.anchor(key) is None:
                return "The outline changed. Select an item in the current chat."
            target = elements.get(cache.live.get(key))
            if target and separator:
                return reader.scroll_to(*target) or "Loaded the heading."
            if target and not aligned:
                aligned = True
                if reader.scroll_to(*target):
                    continue
            if target and block_key in cache.loaded_answers:
                cache.active = block_key
                if cache.blocks[block_key].stopped:
                    return "Question found. Reply stopped."
                return "Restored the answer under its question."
        if not separator:
            if block_key in cache.loaded_answers:
                cache.active = block_key
            return "Scrolled to the saved question position. No answer is visible."
        return "Scrolled to the saved heading position. The heading has not reloaded."

    while not stopped.is_set():
        try:
            action, data = requests.get(timeout=max(0, next_scan - time.monotonic()))
        except Empty:
            action, data = "scan", None

        if action == "stop":
            unwatch_stop()
            return
        if action == "attach":
            unwatch_stop()
            target = data
            token = object()
            try:
                stop_subscription = reader.watch_stop_button(
                    target[0], comtypes.COMObject, lambda token=token: requests.put(("reply_stopped", token))
                )
                stop_token = token
            except capture_errors:
                pass
            action = "reset"
        if action == "reply_stopped" and data is not stop_token:
            continue
        if action == "reset":
            cache.clear()
            viewport = previous = None
        if target is None:
            if action == "jump":
                results.put(("jump", "Attach to ChatGPT Desktop first."))
            next_scan = time.monotonic() + PAUSED_REFRESH_SECONDS
            continue

        hwnd, pid = target
        feedback = None
        refresh_seconds = PAUSED_REFRESH_SECONDS
        if windows.pid(hwnd) != pid:
            unwatch_stop()
            target = viewport = None
            cache.clear()
            status = "The target window closed. Attach again."
        elif windows.is_minimized(hwnd):
            cache.unload()
            status = "Restore ChatGPT Desktop to resume scanning."
        else:
            try:
                previous_identity = cache.identity
                previous_generating = cache.generating_key
                elements = scan(hwnd)
                if action == "reply_stopped":
                    cache.mark_latest_stopped(previous_identity, previous_generating)
                if action == "jump":
                    feedback = jump(hwnd, data, elements)
                total = sum(block.question is not None for block in cache.blocks.values())
                loaded = sum(cache.blocks[key].question is not None for key in cache.loaded_answers)
                status = f"{total} Q&A blocks · {loaded} answers loaded" if total else "No Q&A blocks found yet."
                refresh_seconds = IDLE_REFRESH_SECONDS
                if cache.is_generating:
                    status = f"Generating a reply… · {status}"
                    refresh_seconds = GENERATING_REFRESH_SECONDS
            except capture_errors as error:
                cache.unload()
                status = f"Couldn't read the current view ({type(error).__name__}). The outline is cached."
        if action == "jump":
            results.put(("jump", feedback or status))

        snapshot = (cache.rows(), status)
        if snapshot != previous:
            results.put(("outline", snapshot))
            previous = snapshot
        next_scan = time.monotonic() + refresh_seconds
    unwatch_stop()


def watch_queue_hotkey(results, stopped):
    """Keep the native hotkey on its own Windows message queue."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    modifiers = MOD_ALT | MOD_SHIFT | MOD_NOREPEAT
    if not user32.RegisterHotKey(None, QUEUE_HOTKEY_ID, modifiers, ord("Q")):
        results.put(("queue_hotkey_unavailable", None))
        return
    message = wintypes.MSG()
    try:
        while not stopped.is_set():
            if user32.PeekMessageW(ctypes.byref(message), None, WM_HOTKEY, WM_HOTKEY, PM_REMOVE):
                if message.wParam == QUEUE_HOTKEY_ID:
                    results.put(("queue_hotkey", None))
            stopped.wait(0.05)
    finally:
        user32.UnregisterHotKey(None, QUEUE_HOTKEY_ID)


def status_icon(root, scale, color, cross=False):
    size = max(1, round(10 * scale))
    image = tk.PhotoImage(master=root, width=size, height=size)
    if cross:
        stroke = max(1, round(2 * scale))
        for row in range(size):
            for start in (row, size - 1 - row):
                left = max(0, start - stroke // 2)
                right = min(size, left + stroke)
                image.put(color, to=(left, row, right, row + 1))
    else:
        image.put(color, to=(0, 0, size, size))
    return image


class QuestionBadge:
    """Draw the identifier separately because Tk 8.6 styles the whole row."""

    def __init__(self, root, scale, text_font):
        self.root = root
        self.gap = max(1, round(4 * scale))
        self.font_size = round(text_font.cget("size") * root.tk.call("tk", "scaling"))
        self.text_font = text_font
        self.images = {}
        self.gdi = gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        signatures = (
            ("CreateCompatibleDC", wintypes.HDC, (wintypes.HDC,)),
            ("CreateDIBSection", wintypes.HBITMAP, (wintypes.HDC, ctypes.c_void_p,
             wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD)),
            ("CreateFontW", wintypes.HFONT, (ctypes.c_int,) * 5 + (wintypes.DWORD,) * 8
             + (wintypes.LPCWSTR,)),
            ("SelectObject", wintypes.HANDLE, (wintypes.HDC, wintypes.HANDLE)),
            ("SetTextColor", wintypes.DWORD, (wintypes.HDC, wintypes.DWORD)),
            ("SetBkMode", ctypes.c_int, (wintypes.HDC, ctypes.c_int)),
            ("TextOutW", wintypes.BOOL, (wintypes.HDC, ctypes.c_int, ctypes.c_int,
             wintypes.LPCWSTR, ctypes.c_int)),
            ("GdiFlush", wintypes.BOOL, ()),
            ("DeleteDC", wintypes.BOOL, (wintypes.HDC,)),
            ("DeleteObject", wintypes.BOOL, (wintypes.HANDLE,)),
        )
        for name, result, arguments in signatures:
            function = getattr(gdi, name)
            function.restype = result
            function.argtypes = arguments

    def image(self, identifier, color, marker):
        key = identifier, color, marker
        if key not in self.images:
            self.images[key] = self.draw(identifier, color, marker)
        return self.images[key]

    def draw(self, identifier, color, marker):
        gdi = self.gdi
        left = marker.width() + self.gap if marker else 0
        width = left + self.text_font.measure(identifier) + self.gap
        height = self.text_font.metrics("linespace") + 2
        # A negative height stores scan lines from top to bottom.
        header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        pixels = ctypes.c_void_p()
        dc = gdi.CreateCompatibleDC(None)
        if not dc:
            raise OSError("Could not create a device context for the question identifier.")
        bitmap = text = None
        try:
            bitmap = gdi.CreateDIBSection(dc, header, 0, ctypes.byref(pixels), None, 0)
            text = gdi.CreateFontW(-self.font_size, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 4, 0,
                                   self.text_font.actual("family"))
            if not bitmap or not text:
                raise OSError("Could not allocate a bitmap or font for the question identifier.")
            gdi.SelectObject(dc, bitmap)
            gdi.SelectObject(dc, text)
            ctypes.memset(pixels, 0, width * height * 4)
            gdi.SetBkMode(dc, 1)  # Transparent
            gdi.SetTextColor(dc, 0xFFFFFF)
            if not gdi.TextOutW(dc, left, 1, identifier, len(identifier)) or not gdi.GdiFlush():
                raise OSError("Could not draw the question identifier.")
            mask = ctypes.string_at(pixels, width * height * 4)[::4]
        finally:
            gdi.DeleteDC(dc)
            for handle in (text, bitmap):
                if handle:
                    gdi.DeleteObject(handle)
        rgb = bytes(channel // 257 for channel in self.root.winfo_rgb(color))
        scanlines = b"".join(b"\0" + b"".join(rgb + bytes([alpha]) for alpha in mask[start:start + width])
                             for start in range(0, len(mask), width))

        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(scanlines)) + chunk(b"IEND", b""))
        image = tk.PhotoImage(master=self.root, data=png, format="png")
        if marker:
            image.tk.call(str(image), "copy", str(marker), "-to", 0, (height - marker.height()) // 2)
        return image


class Outline:
    def __init__(self, root, windows, preview_queue_path=None):
        self.root = root
        self.windows = windows
        self.requests, self.results = Queue(), Queue()
        self.stopped = Event()
        self.rows = {}
        self.attaching = False
        self.jumping = False
        self.image_selection = ()

        root.title("ChatGPT Desktop Outline" if preview_queue_path is None
                   else "ChatGPT Desktop Outline + Question Queue Preview")
        scale = root.winfo_fpixels("1i") / 96
        preview = preview_queue_path is not None
        width, height = (820, 665) if preview else (380, 620)
        self.outline_min_size = round(310 * scale), round(300 * scale)
        self.preview_min_size = round(740 * scale), round(470 * scale)
        root.geometry(f"{round(width * scale)}x{round(height * scale)}")
        root.minsize(*(self.preview_min_size if preview else self.outline_min_size))
        for name in ("TkDefaultFont", "TkTextFont"):
            font.nametofont(name).configure(family="Segoe UI", size=10)
        style = ttk.Style(root)
        style.configure("Treeview", font="TkDefaultFont", rowheight=round(25 * scale))
        self.question_font = font.nametofont("TkDefaultFont").copy()
        self.question_font.configure(weight="bold")
        self.question_badge = QuestionBadge(root, scale, self.question_font)
        root.protocol("WM_DELETE_WINDOW", self.close)
        pane = root
        if preview:
            from queue_panel import QueuePanel

            self.queue_visible = True
            self.queue_width = round(width * scale)
            self.queue_sash = round(395 * scale)
            self.preview_outline_min_width = round(350 * scale)
            self.queue_min_width = round(330 * scale)
            self.queue_split = split = tk.PanedWindow(
                root, orient="horizontal", sashwidth=round(7 * scale), sashrelief="raised",
                borderwidth=0,
            )
            split.pack(fill="both", expand=True)
            pane = ttk.Frame(split)
            split.add(pane, minsize=self.preview_outline_min_width, width=self.queue_sash, stretch="always")
            try:
                self.queue_panel = QueuePanel(split, preview_queue_path, self.show_queue, self.question_badge)
            except (OSError, ValueError) as error:
                self.queue_panel = ttk.Frame(split, padding=12)
                ttk.Label(self.queue_panel, text=str(error), wraplength=round(310 * scale)).pack(anchor="w")
            split.add(self.queue_panel, minsize=self.queue_min_width, stretch="always")
            root.after_idle(self.restore_queue_sash)
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(1, weight=1)

        toolbar = ttk.Frame(pane, padding=(10, 10, 10, 6))
        toolbar.grid(row=0, column=0, sticky="ew")
        self.attach_button = ttk.Button(toolbar, text="Attach to window", command=self.attach)
        self.attach_button.pack(side="left")
        self.pin = tk.BooleanVar(value=True)
        ttk.Checkbutton(toolbar, text="Always on top", variable=self.pin,
                        command=lambda: root.attributes("-topmost", self.pin.get())).pack(side="right")
        if preview:
            self.queue_toggle = ttk.Button(toolbar, text="Hide queue", command=self.toggle_queue)
            self.queue_toggle.pack(side="right", padx=(4, 7))
        root.attributes("-topmost", True)

        content = ttk.Frame(pane, padding=(10, 0, 10, 0))
        content.grid(row=1, column=0, sticky="nsew")
        self.tree = ttk.Treeview(content, show="tree", selectmode="browse")
        self.tree.column("#0", minwidth=round(270 * scale), stretch=True)
        self.cached_color = "#7b8593"
        self.tree.tag_configure("cached", foreground=self.cached_color)
        self.tree_style = style
        self.status_icons = {
            "No answer seen": status_icon(root, scale, "#b42318", cross=True),
            "Stopped": status_icon(root, scale, "#9a5800"),
            "Generating…": status_icon(root, scale, "#175cd3"),
        }
        scrollbar = ttk.Scrollbar(content, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Double-1>", self.double_click)
        self.tree.bind("<ButtonRelease-1>", self.activate_cached)
        self.tree.bind("<Return>", lambda _: self.jump_selected())
        if preview and isinstance(self.queue_panel, QueuePanel):
            self.tree.bind("<Control-Shift-Return>", self.queue_panel.copy_prompt)
            Thread(target=watch_queue_hotkey, args=(self.results, self.stopped), daemon=True).start()
        self.tree.bind("<<TreeviewSelect>>", self.update_badge_selection)

        footer = ttk.Frame(pane, padding=(10, 8, 10, 10))
        footer.grid(row=2, column=0, sticky="ew")
        actions = ttk.Frame(footer)
        actions.pack(fill="x")
        ttk.Button(actions, text="Jump to selection", command=self.jump_selected).pack(side="left")
        ttk.Button(actions, text="Clear outline", command=self.reset).pack(side="right")
        self.status = tk.StringVar(value="Attach to your ChatGPT Desktop window.")
        self.feedback = tk.StringVar()
        ttk.Label(footer, textvariable=self.status, wraplength=round(270 * scale)).pack(anchor="w", pady=(5, 0))
        ttk.Label(footer, textvariable=self.feedback, wraplength=round(270 * scale)).pack(anchor="w")

        Thread(target=read_windows, args=(windows, self.requests, self.results, self.stopped),
               daemon=True).start()
        self.poll_timer = root.after(50, self.poll)

    def restore_queue_sash(self):
        if self.queue_visible:
            self.queue_split.update_idletasks()
            self.queue_split.sash_place(0, self.queue_sash, 0)

    def show_queue(self):
        if self.queue_visible:
            return
        self.queue_split.add(self.queue_panel, minsize=self.queue_min_width, stretch="always")
        self.queue_visible = True
        self.queue_toggle.configure(text="Hide queue")
        self.root.minsize(*self.preview_min_size)
        if self.root.state() == "normal":
            self.root.geometry(f"{self.queue_width}x{max(self.root.winfo_height(), self.preview_min_size[1])}")
        self.root.after_idle(self.restore_queue_sash)

    def toggle_queue(self):
        if not self.queue_visible:
            self.show_queue()
            return
        focus = self.root.focus_get()
        while focus is not None and focus is not self.queue_panel:
            focus = focus.master
        if focus is self.queue_panel:
            self.queue_toggle.focus_set()
        self.queue_sash = self.queue_split.sash_coord(0)[0]
        if self.root.state() == "normal":
            self.queue_width = self.root.winfo_width()
        self.queue_split.forget(self.queue_panel)
        self.queue_visible = False
        self.queue_toggle.configure(text="Show queue")
        self.root.minsize(self.preview_outline_min_width, self.outline_min_size[1])
        if self.root.state() == "normal":
            self.root.geometry(f"{self.queue_sash}x{self.root.winfo_height()}")

    def attach(self):
        if self.jumping:
            return
        self.attaching = True
        self.attach_button.state(["disabled"])
        self.feedback.set("")
        self.countdown(3)

    def countdown(self, seconds):
        if seconds:
            self.status.set(f"Switch to ChatGPT Desktop in {seconds}…")
            self.root.after(1000, self.countdown, seconds - 1)
            return
        hwnd = self.windows.foreground()
        pid = self.windows.pid(hwnd) if hwnd else 0
        self.attaching = False
        self.attach_button.state(["!disabled"])
        if not pid or pid == os.getpid():
            self.status.set("Click Attach again, then click the ChatGPT Desktop window.")
            return
        self.render([])
        self.status.set("Reading headings…")
        self.requests.put(("attach", (hwnd, pid)))

    def reset(self):
        if self.jumping or self.attaching:
            return
        self.render([])
        self.feedback.set("")
        self.requests.put(("reset", None))

    def render(self, rows):
        previous = self.rows
        if list(previous.values()) == rows:
            return
        expanded = {key for key in previous if self.tree.item(key, "open")}
        selection = self.tree.selection()
        scroll = self.tree.yview()[0]
        self.rows = {row.key: row for row in rows}
        rebuild = (list(previous) != list(self.rows)
                   or any(previous[row.key].parent != row.parent for row in rows))
        if rebuild:
            self.tree.delete(*self.tree.get_children())
        for row in rows:
            old_row = previous.get(row.key)
            if not rebuild and row == old_row:
                continue
            if row.parent:
                opened = old_row is None or row.key in expanded
            else:
                became_active = row.active and (old_row is None or not old_row.active
                                                or not old_row.available)
                opened = row.available and (became_active or row.key in expanded)
            label, image = self.row_display(row, row.key in selection)
            options = dict(text=label, image=image,
                           tags=() if row.available else ("cached",), open=opened)
            if rebuild:
                self.tree.insert(row.parent, "end", iid=row.key, **options)
            else:
                self.tree.item(row.key, **options)
        if rebuild and selection and selection[0] in self.rows:
            self.tree.selection_set(selection[0])
            self.tree.focus(selection[0])
        if rebuild:
            self.tree.yview_moveto(scroll)

    def row_display(self, row, selected):
        marker = self.status_icons.get(row.status, "")
        if not row.identifier:
            return row.label, marker
        color = self.cached_color if not row.available else self.tree_style.lookup(
            "Treeview", "foreground", default="#202124"
        )
        if selected:
            color = self.tree_style.lookup("Treeview", "foreground", ("selected",), color)
        try:
            return row.label, self.question_badge.image(row.identifier, color, marker)
        except OSError:
            return f"{row.identifier} · {row.label}", marker

    def update_badge_selection(self, event):
        selection = self.tree.selection()
        for key in set(self.image_selection).symmetric_difference(selection):
            row = self.rows.get(key)
            if row and row.identifier:
                label, image = self.row_display(row, key in selection)
                self.tree.item(key, text=label, image=image)
        self.image_selection = selection

    def activate_cached(self, event):
        if self.tree.identify_element(event.x, event.y).endswith("indicator"):
            return
        key = self.tree.identify_row(event.y)
        row = self.rows.get(key)
        if row and not row.parent and not row.available:
            self.tree.selection_set(key)
            self.jump_selected()
            return "break"

    def double_click(self, event):
        if self.tree.identify_element(event.x, event.y).endswith("indicator"):
            return
        key = self.tree.identify_row(event.y)
        if key:
            self.tree.selection_set(key)
            self.jump_selected()
            return "break"

    def jump_selected(self):
        selection = self.tree.selection()
        if not selection or self.attaching or self.jumping:
            return
        if selection[0].endswith("/detail"):
            selection = (selection[0].partition("/")[0],)
        self.jumping = True
        self.feedback.set("Jumping…")
        self.requests.put(("jump", selection[0]))

    def poll(self):
        self.poll_timer = None
        while True:
            try:
                event, data = self.results.get_nowait()
            except Empty:
                break
            if event == "fatal":
                messagebox.showerror("Could not start Windows UI Automation", data, parent=self.root)
                self.close()
                return
            if event == "jump":
                self.jumping = False
                self.feedback.set(data)
            if event == "queue_hotkey":
                if self.root.state() == "iconic":
                    self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
                self.queue_panel.focus_capture()
            if event == "queue_hotkey_unavailable":
                self.queue_panel.feedback.set("Alt+Shift+Q is available while this window has focus.")
            if event == "outline" and not self.attaching:
                rows, status = data
                self.render(rows)
                self.status.set(status)
        self.poll_timer = self.root.after(50, self.poll)

    def close(self):
        if self.poll_timer is not None:
            self.root.after_cancel(self.poll_timer)
        self.stopped.set()
        self.requests.put(("stop", None))
        self.root.destroy()


def main():
    if sys.platform != "win32":
        raise SystemExit("Run this tool in Windows, outside WSL.")
    parser = argparse.ArgumentParser(description="ChatGPT Desktop Outline")
    parser.add_argument("--version", action="version", version=APP_VERSION)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--queue-preview", dest="queue_preview", action="store_true",
                      help="show the Question Queue beside the outline")
    mode.add_argument("--outline-only", dest="queue_preview", action="store_false",
                      help="open the outline by itself")
    parser.set_defaults(queue_preview=getattr(sys, "frozen", False))
    options = parser.parse_args()
    preview_queue_path = None
    if options.queue_preview:
        from question_queue import queue_path

        preview_queue_path = queue_path()
    enable_high_dpi()
    root = tk.Tk()
    Outline(root, Windows(), preview_queue_path)
    root.mainloop()


if __name__ == "__main__":
    main()
