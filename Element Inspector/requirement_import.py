"""Local parser for the supported Gherkin-style requirement format."""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import List, Tuple


_STEP_PATTERN = re.compile(
    r"^\s*(?:Given|When|Then|And|But)\s+(.+?)\s*$",
    re.IGNORECASE,
)
_FEATURE_PATTERN = re.compile(r"^\s*Feature\s*:", re.IGNORECASE)
_RULE_PATTERN = re.compile(r"^\s*Rule\s*:", re.IGNORECASE)
_SCENARIO_PATTERN = re.compile(
    r"^\s*(?:Scenario Outline|Scenario|Background)\s*:",
    re.IGNORECASE,
)
_SCENARIO_OUTLINE_PATTERN = re.compile(
    r"^\s*Scenario Outline\s*:", re.IGNORECASE
)
_SCENARIO_CASE_PATTERN = re.compile(
    r"^\s*Scenario(?:\s+Outline)?\s*:", re.IGNORECASE
)
_EXAMPLES_PATTERN = re.compile(r"^\s*Examples\s*:", re.IGNORECASE)
_TAG_PATTERN = re.compile(r"^\s*(?:@[\w.-]+)(?:\s+@[\w.-]+)*\s*$")
_TABLE_PATTERN = re.compile(r"^\s*\|(.+)\|\s*$")
_SENSITIVE_TARGET_WORDS = {
    "password",
    "passcode",
    "pin",
    "secret",
    "token",
    "credential",
    "api key",
    "access key",
    "email",
    "mail",
    "phone",
    "mobile",
}
_MATCH_NOISE_WORDS = {
    "app",
    "application",
    "button",
    "control",
    "field",
    "menu",
    "page",
    "screen",
    "section",
    "side",
}


@dataclass(frozen=True)
class RequirementAction:
    line_number: int
    action: str
    target: str
    aliases: Tuple[str, ...] = ()
    value: str = ""
    issue: str = ""
    sensitive: bool = False
    destructive: bool = False

    @property
    def display_value(self) -> str:
        return "********" if self.sensitive and self.value else self.value

    @property
    def display_target(self) -> str:
        if not self.aliases:
            return self.target
        return "{} / {}".format(self.target, " / ".join(self.aliases))


def parse_requirement_text(text: str) -> List[RequirementAction]:
    """Parse Gherkin steps and their following data tables into actions."""
    parsed = []
    lines = text.splitlines()
    feature_mode = any(_FEATURE_PATTERN.match(line) for line in lines)
    in_scenario = not feature_mode
    in_examples = False
    scenario_count = 0
    multiple_scenarios_line = None
    current_line = None
    current_text = ""
    current_rows = []

    def add_current_step() -> None:
        if current_line is None:
            return
        parsed.extend(
            _parse_step(current_line, current_text, current_rows)
        )

    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#") or _TAG_PATTERN.match(line):
            continue

        if _FEATURE_PATTERN.match(line) or _RULE_PATTERN.match(line):
            add_current_step()
            current_line = None
            current_text = ""
            current_rows = []
            in_scenario = False if feature_mode else in_scenario
            continue
        if _SCENARIO_PATTERN.match(line):
            add_current_step()
            current_line = None
            current_text = ""
            current_rows = []
            in_scenario = True
            in_examples = False
            if _SCENARIO_CASE_PATTERN.match(line):
                scenario_count += 1
                if scenario_count == 2:
                    multiple_scenarios_line = line_number
            if _SCENARIO_OUTLINE_PATTERN.match(line):
                parsed.append(
                    RequirementAction(
                        line_number,
                        "Manual review",
                        "Scenario Outline",
                        issue="Scenario Outline examples are not supported.",
                    )
                )
            continue
        if _EXAMPLES_PATTERN.match(line):
            add_current_step()
            current_line = None
            current_text = ""
            current_rows = []
            in_examples = True
            continue
        if (feature_mode and not in_scenario) or in_examples:
            continue

        table_match = _TABLE_PATTERN.match(line)
        if table_match and current_line is not None:
            current_rows.append(
                tuple(cell.strip() for cell in table_match.group(1).split("|"))
            )
            continue

        step_match = _STEP_PATTERN.match(line)
        if step_match:
            add_current_step()
            current_line = line_number
            current_text = step_match.group(1).strip()
            current_rows = []
            continue

        if current_line is not None:
            add_current_step()
        current_line = line_number
        current_text = line
        current_rows = []

    add_current_step()
    if not parsed:
        raise ValueError(
            "No requirement steps were found. Use Given/When/Then steps "
            "or one action sentence per line."
        )
    if multiple_scenarios_line is not None:
        parsed.insert(
            0,
            RequirementAction(
                multiple_scenarios_line,
                "Manual review",
                "Multiple scenarios",
                issue=(
                    "Import one Scenario at a time; split this file into "
                    "separate requirement files."
                ),
            ),
        )
    return parsed


def requirement_match_score(
    targets: Tuple[str, ...], accessible_name: str
) -> float:
    """Score how closely an accessible UIA name matches requirement wording."""
    candidate = _normalize_for_match(accessible_name)
    if not candidate:
        return 0.0
    candidate_words = set(candidate.split())
    best_score = 0.0
    for target in targets:
        normalized_target = _normalize_for_match(target)
        if not normalized_target:
            continue
        if normalized_target == candidate:
            return 1.0
        target_words = set(normalized_target.split())
        overlap = len(target_words.intersection(candidate_words))
        token_score = overlap / max(len(target_words), len(candidate_words))
        best_score = max(
            best_score,
            token_score,
            SequenceMatcher(None, normalized_target, candidate).ratio(),
        )
    return best_score


def _parse_step(
    line_number: int, step_text: str, rows: List[Tuple[str, ...]]
) -> List[RequirementAction]:
    text = re.sub(r"^(?:the\s+)?user\s+", "", step_text, flags=re.IGNORECASE)
    text = text.strip().rstrip(".")

    launch_match = re.match(
        r"^(?:launch(?:es)?|open(?:s)?|start(?:s)?)\s+(.+?)$",
        text,
        re.IGNORECASE,
    )
    if launch_match and re.search(
        r"\b(?:application|app)\b", launch_match.group(1), re.IGNORECASE
    ):
        target = _clean_target(launch_match.group(1))
        value = _single_cell_value(rows)
        value = value.strip().strip("\"'")
        issue = ""
        if not value:
            issue = "Add the application's .exe or .lnk path in a table row."
        elif not re.search(r"\.(?:exe|lnk)$", value, re.IGNORECASE):
            issue = "The application path must end in .exe or .lnk."
        return [
            RequirementAction(
                line_number, "Open application", target, value=value,
                issue=issue,
            )
        ]

    verify_state_match = re.match(
        r"^(?:verify|verifies|validate|validates|check|checks|confirm|"
        r"confirms)\s+(.+?)\s+(?:is\s+)?(checked|unchecked)$",
        text,
        re.IGNORECASE,
    )
    if verify_state_match:
        target = _clean_target(verify_state_match.group(1))
        action = (
            "Verify checked"
            if verify_state_match.group(2).casefold() == "checked"
            else "Verify unchecked"
        )
        return [
            RequirementAction(
                line_number,
                action,
                target,
                issue="" if target else "Specify the checkbox to verify.",
            )
        ]

    check_match = re.match(
        r"^(check|checks|uncheck|unchecks)\s+(.+?)$",
        text,
        re.IGNORECASE,
    )
    if check_match:
        action = (
            "Check"
            if check_match.group(1).casefold().startswith("check")
            else "Uncheck"
        )
        target = _clean_target(check_match.group(2))
        return [
            RequirementAction(
                line_number,
                action,
                target,
                issue="" if target else "Specify the checkbox to update.",
            )
        ]

    verify_match = re.match(
        r"^(?:verify|verifies|validate|validates|check|checks|confirm|"
        r"confirms)\s+(.+?)$",
        text,
        re.IGNORECASE,
    )
    if verify_match:
        target = _clean_target(verify_match.group(1))
        value = _single_cell_value(rows)
        return [
            RequirementAction(
                line_number,
                "Verify text" if value else "Verify object",
                target,
                value=value,
                issue="" if target else "Specify what should be verified.",
            )
        ]

    press_key_match = re.match(
        r"^(?:press|presses|hit|hits)\s+"
        r"(enter|tab|escape|esc|backspace|delete|"
        r"up|down|left|right)(?:\s+key)?"
        r"(?:\s+(?:in|on|for)\s+(.+?))?$",
        text,
        re.IGNORECASE,
    )
    if press_key_match:
        key_name = press_key_match.group(1).casefold()
        key = {
            "enter": "ENTER",
            "tab": "TAB",
            "escape": "ESC",
            "esc": "ESC",
            "backspace": "BACKSPACE",
            "delete": "DELETE",
            "up": "UP",
            "down": "DOWN",
            "left": "LEFT",
            "right": "RIGHT",
        }[key_name]
        target = _clean_target(
            press_key_match.group(2) or "focused control"
        )
        return [
            RequirementAction(
                line_number,
                "Press key",
                target,
                value="{{{}}}".format(key),
            )
        ]

    robot_keys_match = re.match(
        r"^(?:press(?:es)?|send(?:s)?)\s+(?:robot\s+)?keys?\s+"
        r"(.+?)(?:\s+(?:in|on|for)\s+(.+?))?$",
        text,
        re.IGNORECASE,
    )
    if robot_keys_match:
        value = _single_cell_value(rows) or robot_keys_match.group(1)
        value = value.strip().strip("\"'")
        target = _clean_target(
            robot_keys_match.group(2) or "focused control"
        )
        return [
            RequirementAction(
                line_number,
                "Robot Keys",
                target,
                value=value,
                issue="" if value else "Specify one or more keyboard keys.",
            )
        ]

    scroll_until_match = re.match(
        r"^scrolls?\s+until\s+(.+?)\s+is\s+visible\s+using\s+"
        r"([+-]?[0-9]+)\s*,\s*([+-]?[0-9]+)$",
        text,
        re.IGNORECASE,
    )
    if scroll_until_match:
        return [
            RequirementAction(
                line_number,
                "Scroll until visible",
                _clean_target(scroll_until_match.group(1)),
                value="{},{}".format(
                    scroll_until_match.group(2),
                    scroll_until_match.group(3),
                ),
            )
        ]

    scroll_match = re.match(
        r"^scrolls?\s+(?:(?:([+-]?[0-9]+)\s*,\s*([+-]?[0-9]+))"
        r"|(up|down)(?:\s+([0-9]+))?)"
        r"(?:\s+(?:in|on|for)\s+(.+?))?$",
        text,
        re.IGNORECASE,
    )
    if scroll_match:
        if scroll_match.group(1) is not None:
            value = "{},{}".format(
                scroll_match.group(1), scroll_match.group(2)
            )
            target_value = scroll_match.group(5)
        else:
            direction = scroll_match.group(3).upper()
            steps = scroll_match.group(4) or "1"
            value = "{} {}".format(direction, steps)
            target_value = scroll_match.group(5)
        target = _clean_target(target_value or "focused control")
        return [
            RequirementAction(
                line_number,
                "Scroll",
                target,
                value=value,
            )
        ]

    type_match = re.match(
        r"^(?:enter|enters|type|types|fill|fills|input|inputs)\s+(.+?)$",
        text,
        re.IGNORECASE,
    )
    if type_match:
        subject = type_match.group(1).strip()
        all_fields = bool(
            re.search(r"\ball\s+(?:the\s+)?required\s+fields\b", subject, re.I)
        )
        if all_fields:
            field_actions = _parse_field_table(line_number, rows)
            if field_actions:
                return field_actions
            return [
                RequirementAction(
                    line_number,
                    "Type",
                    "required fields",
                    issue=(
                        "Add a table with field and value columns; one "
                        "requirement step is needed for each field."
                    ),
                )
            ]

        target, aliases = _type_target(subject)
        value = _single_cell_value(rows)
        issue = ""
        if not target:
            issue = "Specify the input field."
        elif not value:
            issue = "Add the value to type in a single-cell table row."
        sensitive = _is_sensitive(target, aliases)
        return [
            RequirementAction(
                line_number,
                "Type",
                target,
                aliases=aliases,
                value=value,
                issue=issue,
                sensitive=sensitive,
            )
        ]

    click_match = re.match(
        r"^(?:double[\s-]?click|double[\s-]?clicks)\s+(.+?)$",
        text,
        re.IGNORECASE,
    )
    if click_match:
        target = _clean_target(click_match.group(1))
        return [
            RequirementAction(
                line_number,
                "Double-click",
                target,
                issue="" if target else "Specify the control to double-click.",
            )
        ]

    click_match = re.match(
        r"^(?:right[\s-]?click|right[\s-]?clicks)\s+(.+?)$",
        text,
        re.IGNORECASE,
    )
    if click_match:
        target = _clean_target(click_match.group(1))
        return [
            RequirementAction(
                line_number,
                "Right-click",
                target,
                issue="" if target else "Specify the control to right-click.",
            )
        ]

    select_match = re.match(
        r"^(?:select|choose)\s+(.+?)\s+(?:from|in)\s+(.+?)$",
        text,
        re.IGNORECASE,
    )
    if select_match:
        value = _single_cell_value(rows) or _clean_target(
            select_match.group(1)
        )
        target = _clean_target(select_match.group(2))
        return [
            RequirementAction(
                line_number,
                "Select",
                target,
                value=value,
                issue=(
                    "" if target and value
                    else "Specify a dropdown and the option to select."
                ),
            )
        ]

    clear_match = re.match(
        r"^(?:clear|clears|empty|empties)\s+(.+?)$",
        text,
        re.IGNORECASE,
    )
    if clear_match:
        target = _clean_target(clear_match.group(1))
        return [
            RequirementAction(
                line_number,
                "Clear",
                target,
                issue="" if target else "Specify the input field to clear.",
            )
        ]

    click_match = re.match(
        r"^(?:click|clicks|press|presses)\s+(.+?)$",
        text,
        re.IGNORECASE,
    )
    if click_match:
        target_phrase = re.sub(
            r"\bto\s+(?:create|open|save|delete|add|remove|continue|"
            r"proceed|submit|edit|update)\b.*$",
            "",
            click_match.group(1),
            flags=re.IGNORECASE,
        )
        target = _clean_target(target_phrase)
        normalized = _normalize(target)
        destructive = any(
            word in normalized.split()
            for word in ("delete", "remove", "submit", "save")
        )
        return [
            RequirementAction(
                line_number,
                "Click",
                target,
                issue="" if target else "Specify the control to click.",
                destructive=destructive,
            )
        ]

    return [
        RequirementAction(
            line_number,
            "Manual review",
            _clean_target(text),
            issue="This sentence is not in the supported action format.",
        )
    ]


def _parse_field_table(
    line_number: int, rows: List[Tuple[str, ...]]
) -> List[RequirementAction]:
    field_rows = list(rows)
    if field_rows and len(field_rows[0]) == 2:
        header = tuple(_normalize(cell) for cell in field_rows[0][:2])
        if header[0] in ("field", "input") and header[1] in (
            "value",
            "test data",
        ):
            field_rows = field_rows[1:]

    actions = []
    for row in field_rows:
        if len(row) != 2:
            actions.append(
                RequirementAction(
                    line_number,
                    "Manual review",
                    "required fields",
                    issue=(
                        "Each required-field table row must have exactly "
                        "a field name and a value."
                    ),
                )
            )
            continue
        target = _clean_target(row[0])
        value = row[1].strip()
        if not target:
            actions.append(
                RequirementAction(
                    line_number,
                    "Manual review",
                    "required fields",
                    issue="Add a field name to every required-field row.",
                )
            )
            continue
        if not value:
            actions.append(
                RequirementAction(
                    line_number,
                    "Type",
                    target,
                    issue="Provide a value for the required field.",
                )
            )
            continue
        actions.append(
            RequirementAction(
                line_number,
                "Type",
                target,
                value=value,
                sensitive=_is_sensitive(target, ()),
            )
        )
    return actions


def _type_target(subject: str) -> Tuple[str, Tuple[str, ...]]:
    match = re.match(r"^(.+?)\s+(?:in|into)\s+(.+?)$", subject, re.I)
    if match:
        value_name = _clean_target(match.group(1))
        field_name = _clean_target(match.group(2))
        aliases = (value_name,) if value_name and value_name != field_name else ()
        return field_name, aliases
    return _clean_target(subject), ()


def _single_cell_value(rows: List[Tuple[str, ...]]) -> str:
    if len(rows) == 1 and len(rows[0]) == 1:
        return rows[0][0].strip()
    return ""


def _clean_target(value: str) -> str:
    cleaned = re.sub(
        r"\b(?:the|a|an|side\s+menu|side\s+navigation|button|field|control|"
        r"check\s*box|drop\s*down|combo\s*box|screen|page|application|app)\b",
        " ",
        value,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\b(?:is\s+)?(?:displayed|visible|shown)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .:-")
    return cleaned


def _normalize(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()
    normalized = re.sub(r"\buser\s+name\b", "username", normalized)
    words = []
    for word in normalized.split():
        if word in ("the", "a", "an", "enter", "your"):
            continue
        if len(word) > 3 and word.endswith("s"):
            word = word[:-1]
        words.append(word)
    return " ".join(words)


def _normalize_for_match(value: str) -> str:
    return " ".join(
        word
        for word in _normalize(value).split()
        if word not in _MATCH_NOISE_WORDS
    )


def _is_sensitive(target: str, aliases: Tuple[str, ...]) -> bool:
    words = set(_normalize(target).split())
    for alias in aliases:
        words.update(_normalize(alias).split())
    return bool(words.intersection(_SENSITIVE_TARGET_WORDS))
