"""Read conference agenda metadata and add recording URLs without data loss."""
from __future__ import annotations

import calendar
import datetime
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

EVENT_LINE = re.compile(r"^\*\s+(\d{1,2})(?:\s*[-–]\s*\d{1,2})?\s*:\s*\[([^]]+)]\((https?://[^)]+)\)(.*)$")
RECORDING = re.compile(
    r"(?:^|,)recording:(?:\[[^]]*]\((https?://[^)]+)\)|(https?://[^,\s]+))"
)


def folded(value: object) -> str:
    """Normalize spelling for comparisons while preserving meaningful words."""
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def name_key(value: object, *, include_year: bool = True) -> str:
    """Return a punctuation-insensitive conference key."""
    value = re.sub(r"\b20\d{2}\b", " ", folded(value)) if not include_year else folded(value)
    return " ".join(value.split())


def url_key(value: object) -> str:
    """Compare canonical HTTP URLs without scheme, trailing slash, or fragment."""
    try:
        parts = urlsplit(str(value or "").strip())
    except ValueError:
        return ""
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return ""
    path = parts.path.rstrip("/") or "/"
    query = "&".join(
        item for item in parts.query.split("&")
        if item and not item.casefold().startswith("utm_")
    )
    return urlunsplit(("", parts.hostname.casefold(), path, query, "")).removeprefix("//")


@dataclass(frozen=True)
class AgendaEvent:
    event_id: str
    name: str
    start_date: str
    url: str
    location: str


class MetadataStore:
    """A line-preserving METADATA.csv store with append-only recording updates."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lines = self.path.read_text(encoding="utf-8").splitlines(keepends=True)
        self._indices: dict[str, list[int]] = {}
        for index, line in enumerate(self.lines):
            event_id = self.event_id_at(index)
            if event_id:
                self._indices.setdefault(event_id, []).append(index)

    @staticmethod
    def _newline(line: str) -> str:
        return "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""

    def event_id_at(self, index: int) -> str:
        if index == 0:
            return ""
        line = self.lines[index].strip("\r\n")
        if not line:
            return ""
        delimiter = re.search(r",(?=(?:attendees|recording):)", line)
        if delimiter:
            return line[: delimiter.start()].strip()
        return line.split(",", 1)[0].strip()

    def recording_at(self, index: int) -> str:
        match = RECORDING.search(self.lines[index].strip("\r\n"))
        return (match.group(1) or match.group(2)) if match else ""

    def recording_for(self, event_id: str) -> str:
        """Return the first recording already associated with this exact event ID."""
        for index in self._indices.get(event_id, []):
            recording = self.recording_at(index)
            if recording:
                return recording
        return ""

    def add_recording(self, event_id: str, recording_url: str) -> str:
        """Add one recording field. Existing recordings are never replaced."""
        if not re.match(r"^\d{4}-\d{2}-\d{2}-.+", event_id, re.DOTALL):
            raise ValueError(f"invalid event ID: {event_id!r}")
        parts = urlsplit(recording_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc or "," in recording_url:
            raise ValueError(f"invalid recording URL: {recording_url!r}")
        indices = self._indices.get(event_id)
        if indices:
            for index in indices:
                existing = self.recording_at(index)
                if existing:
                    return "existing"
            index = indices[0]
            newline = self._newline(self.lines[index])
            body = self.lines[index][: -len(newline)] if newline else self.lines[index]
            self.lines[index] = f"{body},recording:{recording_url}{newline or chr(10)}"
            return "updated"
        self.lines.append(f"{event_id},recording:{recording_url}\n")
        self._indices[event_id] = [len(self.lines) - 1]
        return "created"

    def save(self) -> None:
        """Atomically persist metadata while preserving unrelated line contents."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="", dir=self.path.parent,
                prefix=f".{self.path.name}.", suffix=".tmp", delete=False,
            ) as output:
                output.writelines(self.lines)
                temporary = Path(output.name)
            temporary.chmod(self.path.stat().st_mode)
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def _month_numbers() -> dict[str, int]:
    result = {calendar.month_name[number].casefold(): number for number in range(1, 13)}
    result.update({calendar.month_abbr[number].casefold(): number for number in range(1, 13)})
    return result


def parse_agenda(paths: list[Path]) -> list[AgendaEvent]:
    """Parse standard dated conference links from README and archive Markdown."""
    events: list[AgendaEvent] = []
    months = _month_numbers()
    for path in paths:
        if not path.is_file():
            continue
        year = 0
        month = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            year_heading = re.match(r"^##\s+(20\d{2})\s*$", line)
            if year_heading:
                year = int(year_heading.group(1))
                month = 0
                continue
            if path.stem.isdigit() and len(path.stem) == 4:
                year = int(path.stem)
            month_heading = re.match(r"^###\s+([A-Za-z]+)\s*$", line)
            if month_heading:
                month = months.get(month_heading.group(1).casefold(), 0)
                continue
            match = EVENT_LINE.match(line)
            if not match or not year or not month:
                continue
            day, name, url, trailing = match.groups()
            try:
                start = datetime.date(year, month, int(day)).isoformat()
            except ValueError:
                continue
            location = trailing.split("<a ", 1)[0].strip().lstrip("-").strip()
            events.append(AgendaEvent(f"{start}-{name.strip()}", name.strip(), start, url, location))
    return events


def event_id_for_row(row: dict, agenda_events: list[AgendaEvent]) -> str:
    """Resolve a source row to an agenda event, or construct its metadata ID."""
    name = str(row.get("name") or "Unnamed conference").strip()
    start = str(row.get("event_date") or "TBA")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", start):
        raise ValueError(f"conference has no usable start date: {name} ({start})")
    exact_name = name_key(name)
    source_url = url_key(row.get("event_url"))
    same_date = [event for event in agenda_events if event.start_date == start]
    exact = [event for event in same_date if name_key(event.name) == exact_name]
    if len(exact) == 1:
        return exact[0].event_id
    if source_url:
        by_url = [event for event in same_date if url_key(event.url) == source_url]
        if len(by_url) == 1:
            return by_url[0].event_id
    return f"{start}-{name}"
