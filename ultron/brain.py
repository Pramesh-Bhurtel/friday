"""Uses the AI model to turn a free-form request into ONE action.

The model's output is untrusted. It can only name an action from CHOICES, and
that action then goes through Assistant.do(), exactly like typed input.
There is deliberately no "confirm" choice, the model is never told the id of
a waiting request, and it never sees file contents or command output.
"""
import json
import re

from .safety import Refused

CHOICES = ["chat", "open", "web_search", "search_files", "set_volume",
           "volume_up", "volume_down", "mute", "unmute", "memory",
           "delete", "run_command", "shutdown", "restart", "cancel"]

SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": CHOICES},
        "argument": {"type": "string", "maxLength": 300},
        "reply": {"type": "string", "maxLength": 500},
    },
    "required": ["action", "argument", "reply"],
    "additionalProperties": False,
}

PROMPT = """You are Friday, a calm voice assistant on a Windows PC. Turn the user's request into one JSON object with "action", "argument" and "reply".

Actions:
- open: open an app or website. argument = its name, e.g. "notepad" or "youtube"
- web_search: look something up online, or for live facts like news and weather. argument = search words
- search_files: find files on this PC. argument = words from the file name only
- set_volume: argument = a number 0 to 100
- volume_up, volume_down, mute, unmute, memory, shutdown, restart, cancel: argument = ""
- delete: delete a file or folder. argument = its exact name or path
- run_command: argument = a PowerShell command. Only if the user asks for a command. Never for shutdown, restart or delete
- chat: anything else, such as questions and conversation. argument = "", reply = your answer in one or two short sentences

For every action except chat, reply = "".
In chat you cannot do anything on the PC, so never claim you did something.
If several things are asked, choose the first.

Examples:
"it's too loud in here" -> {"action":"volume_down","argument":"","reply":""}
"I need to do some sums" -> {"action":"open","argument":"calculator","reply":""}
"where did I put my tax form" -> {"action":"search_files","argument":"tax","reply":""}
"get rid of old.txt" -> {"action":"delete","argument":"old.txt","reply":""}
"it froze, reboot" -> {"action":"restart","argument":"","reply":""}
"why is the sky blue" -> {"action":"chat","argument":"","reply":"Air scatters blue light more than red light."}"""

RISKY = {"delete", "run_command", "shutdown", "restart"}
_NEEDS = {"open": "name", "web_search": "query", "search_files": "query",
          "delete": "target", "run_command": "command"}


class Brain:
    def __init__(self, model):
        self.model = model
        self._history: list[dict] = []    # last two exchanges, for follow-ups

    def decide(self, text: str) -> tuple[str, dict]:
        """Returns ("chat", {"reply": ...}) or an action for Assistant.do()."""
        if len(text) > 500:
            raise Refused("That's too long for me. Please say it more briefly.")
        user = {"role": "user", "content": text}
        raw = self.model.ask([{"role": "system", "content": PROMPT},
                              *self._history, user], SCHEMA)
        action, args = self.read(raw)
        if action in RISKY:
            # Forget it, so a later "yes" or "do it" can't bring it back.
            self._history = []
            return action, args
        self._history = [*self._history, user,
                         {"role": "assistant", "content": raw[:600]}][-4:]
        return action, args

    @staticmethod
    def read(raw: str) -> tuple[str, dict]:
        """Strictly check the model's answer; anything odd is rejected."""
        unclear = Refused("Sorry, I didn't understand that. Try saying it differently.")
        try:
            data = json.loads(raw)
            action, arg, reply = data["action"], data["argument"], data["reply"]
        except (ValueError, KeyError, TypeError):
            raise unclear from None
        if action not in CHOICES or not isinstance(arg, str) or not isinstance(reply, str):
            raise unclear
        arg = arg.strip()
        if action == "chat":
            if not reply.strip():
                raise unclear
            return "chat", {"reply": reply.strip()}
        if action in _NEEDS:
            if not arg:
                raise unclear
            return action, {_NEEDS[action]: arg}
        if action == "set_volume":
            number = re.search(r"\d+", arg)
            if not number:
                raise Refused("What volume would you like, from 0 to 100?")
            return action, {"percent": int(number[0])}
        if action in ("volume_up", "volume_down"):
            return "change_volume", {"delta": 10 if action == "volume_up" else -10}
        return action, {}
