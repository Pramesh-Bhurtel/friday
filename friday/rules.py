"""Direct rules for simple requests: instant, and no AI model needed."""
import re

# Only sound words may follow, so a misheard "mute junk.txt" isn't a command
_SOUND = (r"(?: (?:the |my |this |all )?(?:sounds?|volume|audio|pc|computer|laptop|speakers?"
          r"|music|video|youtube|everything|it|all))?(?: now)?")

_RULES = [
    (r"(?:cancel|stop|never ?mind|abort)(?: (?:it|that|the )?(?:shut ?down|restart)?)?", "cancel", None),
    (r"no|no thanks|wait|don'?t(?: do (?:it|that))?|forget (?:it|that|about it)", "cancel", None),
    (r"(?:yes|yeah|yep|ok(?:ay)?|sure|go ahead|do it|confirm|approve)(?:[ ,]+(?:yes|do it|it|that|go ahead|confirm|for me|now))*", "not_confirmed", None),
    (r"(?:un ?mute (?:the |your |friday'?s )?voice|(?:turn )?(?:the |your )?voice on|unmute friday)", "unmute_voice", None),
    (r"(?:mute (?:the |your |friday'?s )?voice|(?:turn )?(?:the |your )?voice off|mute friday)", "mute_voice", None),
    (r"stop (?:talking|speaking)|(?:be )?quiet|shush|shut up", "stop_talking", None),
    (r"(?:list |show )?voices", "voices", None),
    (r"(?:use |change |switch )?(?:to )?(?:the )?voice (?:to )?(cori|jenny|kristin|john|norman|[1-5])", "use_voice", "name"),
    (r"(?:list |show )?(?:mics?|microphones?)", "mics", None),
    (r"(?:mic|microphone) settings", "mic_settings", None),
    (r"(?:use |change |switch )?(?:to )?(?:the )?(?:mic|microphone) (?:to )?(\d{1,2}|default)", "use_mic", "name"),
    (r"(?:turn )?(?:the )?wake word on|turn on (?:the )?wake word", "wake_on", None),
    (r"(?:turn )?(?:the )?wake word off|turn off (?:the )?wake word|stop listening", "wake_off", None),
    (r"(?:switch to |turn on |go to )?real mode(?: on)?", "real_mode", None),
    (r"(?:switch to |turn on |go to |back to )?practice mode(?: on)?|real mode off|turn off real mode", "practice_mode", None),
    (r"unload (?:everything|all)", "unload_all", None),
    (r"silence", "mute", None),
    (rf"un ?mute{_SOUND}", "unmute", None),
    (rf"mute{_SOUND}", "mute", None),
    (r"(?:what(?:'s| is) the )?volume(?: level)?", "get_volume", None),
    (r"(?:set |turn )?(?:the )?volume (?:to |at )?(\d{1,3})(?: ?%| percent)?", "set_volume", "percent"),
    (r"(?:turn )?(?:the )?volume up|turn up the volume|louder", "change_volume", 10),
    (r"(?:turn )?(?:the )?volume down|turn down the volume|quieter", "change_volume", -10),
    (r"(?:show )?memory(?: use| usage)?", "memory", None),
    (r"unload(?: (?:the )?(?:ai|model|ai model))?", "unload", None),
    (r"(?:shut ?down|power off|turn off)(?: (?:the |my |this )?(?:pc|computer|laptop))?", "shutdown", None),
    (r"(?:restart|reboot)(?: (?:the |my |this )?(?:pc|computer|laptop))?", "restart", None),
    (r"(?:run|execute)(?: (?:the )?command)? (.+)", "run_command", "command"),
    (r"(?:delete|remove)(?: (?:the )?(?:file|folder))? (.+)", "delete", "target"),
    (r"(?:search (?:the )?(?:web|internet) for|google) (.+)", "web_search", "query"),
    (r"(?:find(?! out\b)|search(?: for)?|look for)(?: (?:my |the |a )?files?(?: (?:named|called))?)? (.+)", "search_files", "query"),
    (r"(?:open|launch|start|go to)(?: (?:the )?(?:app|website|site))? (.+)", "open", "name"),
]


def parse(text: str) -> tuple[str, dict] | None:
    text = text.strip()
    text = re.sub(r"^(?:hey )?friday[,:]?\s+", "", text, flags=re.I)
    text = re.sub(r"^please\s+", "", text, flags=re.I)
    polite = re.sub(r"[, ]+please[.!? ]*$", "", text, flags=re.I)
    for pattern, action, arg in _RULES:
        # Keep command text and file names exactly as typed.
        body = text if action in ("run_command", "delete") else polite.rstrip(".!? ")
        m = re.fullmatch(pattern, body, re.I)
        if not m:
            continue
        if action == "change_volume":
            return action, {"delta": arg}
        if arg == "percent":
            return action, {arg: int(m[1])}
        return action, ({arg: m[1].strip()} if arg else {})
    return None
