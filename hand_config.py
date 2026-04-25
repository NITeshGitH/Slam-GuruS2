from utilss.hand_config_manager import DEFAULT_CONFIG

TURN_TIMEOUT      = DEFAULT_CONFIG["turn_timeout"]
TOSS_TIMEOUT      = DEFAULT_CONFIG["toss_timeout"]
AUTO_WIN_SCORE    = DEFAULT_CONFIG["auto_win_score"]
MIN_PIN_SCORE     = DEFAULT_CONFIG["min_pin_score"]
MAX_RECOVERY_USES = DEFAULT_CONFIG["max_recovery_uses"]
BAR_LENGTH        = DEFAULT_CONFIG["bar_length"]
MAX_AFK_WARNINGS  = DEFAULT_CONFIG["max_afk_warnings"]

# ── GIF Pools — Move GIFs ────────────────────────────────────────────────────
MOVE_GIFS: dict[str, list[str]] = {
    "Blocked": [
        "https://cdn.discordapp.com/attachments/1414261652248985763/1470958364614725663/counter_block.gif?ex=69dba17b&is=69da4ffb&hm=47d83cf97d4719e02db406fffa03f6015f6364a5355e8a461fecb042f2c6baec&",
        "https://media.discordapp.net/attachments/1414261652248985763/1470959105580597398/counter_block-1.gif?ex=69daf96b&is=69d9a7eb&hm=94fae75d1909deb9936fc5ee8def169a15db31e898d79b5ba022a3910f29fa86&=&width=500&height=281",
    ],
    "Punch": [
        "https://tenor.com/view/roman-reigns-wwe-roman-reigns-roman-reigns-wwe-smackdown-wwe-smackdown-gif-11032368999913077301",
        "https://tenor.com/view/pat-mcafee-spinning-elbow-austin-theory-wwe-wrestlemania-gif-25433990",
        "https://media.tenor.com/5Ym6y5jW5fgAAAAC/wwe-smackdown.gif",
    ],
    "Kick": [
        "https://tenor.com/view/black-mass-aleister-black-malakai-black-wwe-spinning-back-kick-gif-9002771828545265659",
        "https://tenor.com/view/sheamus-brogue-kick-randy-orton-wwe-smack-down-gif-18269724",
        "https://media.tenor.com/XLGsMFkSTlsAAAAC/wwe-kick.gif",
    ],
    "Grapple": [
        "https://tenor.com/view/wwf-wwe-wwf-kane-chokeslam-kane-chokeslam-gif-13198374691595968461",
        "https://tenor.com/view/roman-reigns-wwe-roman-reigns-roman-reigns-wwe-roman-reigns-return-wwe-roman-reigns-return-gif-15723472669747211705",
        "https://tenor.com/view/wwf-wwe-wwf-kane-chokeslam-kane-chokeslam-gif-13198374691595968461",
    ],
    "RKO": [
        "https://tenor.com/view/ksi-got-rko-by-randy-orton-randy-orton-ksi-wwe-rko-gif-9153349458363946542",
        "https://tenor.com/view/randy-orton-wwe-randy-orton-randy-orton-wwe-elimination-chamber-wwe-elimination-chamber-gif-263372991884874608",
        "https://media.tenor.com/TkT7h0N0dZoAAAAC/rko.gif",
    ],
    "Finisher": [
        "https://tenor.com/view/matt-jackson-young-bucks-big-show-chokeslam-table-gif-17769057",
        "https://media.tenor.com/JEHObLi_RLIAAAAC/wwe-tombstone.gif",
        "https://media.tenor.com/fD38g2z99JkAAAAC/wwe-finisher.gif",
        "https://media.tenor.com/W3OXIoF0xdsAAAAC/wwe-f5.gif",
    ],
}

# ── GIF Pools — Event GIFs ───────────────────────────────────────────────────
MISC_GIFS: dict[str, list[str]] = {
    "pin_attempt": [
        "https://tenor.com/view/wwe-pin-jey-uso-roman-reigns-gif-12537118418692795019",
        "https://media.tenor.com/ncJPiuRqgGEAAAAC/wwe-pinfall.gif",
    ],
    "kickout": [
        "https://media.tenor.com/gCqR7iBG_-oAAAAC/wwe-kickout.gif",
        "https://media.tenor.com/K6mnxilP8AMAAAAC/wwe-kick-out.gif",
    ],
    "hot_tag": [
        "https://media.tenor.com/iTOo8I2XH8AAAAAC/wwe-hot-tag.gif",
        "https://media.tenor.com/KlBXEMRCyM0AAAAC/wwe-tag.gif",
    ],
    "normal_tag": [
        "https://media.tenor.com/aKhPXSQrVaoAAAAC/wwe-tag.gif",
    ],
    "auto_win": [
        "https://media.tenor.com/KuLkOJTZnr4AAAAC/wwe-celebration.gif",
        "https://media.tenor.com/eyCzSqMTv8AAAAAC/wwe-winner.gif",
    ],
    "pin_win": [
        "https://tenor.com/view/yeah-lets-go-pin-three-count-win-gif-15673686",
        "https://media.tenor.com/vMmpBb13dh4AAAAC/wwe-pin.gif",
    ],
    "toss": [
        "https://media.tenor.com/v8JoT3AiHCQAAAAC/wwe-coin-toss.gif",
        "https://media.tenor.com/l-3PV9IqpNoAAAAC/wwe-opening.gif",
    ],
    "timeout_forfeit": [
        "https://media.tenor.com/SkuIk5oJi10AAAAC/wwe-walkout.gif",
    ],
    "escape": [
        "https://tenor.com/view/wwe-pin-jey-uso-roman-reigns-gif-12537118418692795019",
        "https://tenor.com/view/wwe-bwe-wrestlemania-41-finn-balor-impedindo-o-pinfall-gif-1960056365704914256",
        "https://media.tenor.com/R1j6JVKrPcEAAAAC/wwe-escape.gif",
    ],
}

# ── Embed Colour Palette ─────────────────────────────────────────────────────
COLOR_ATTACKER_AHEAD = 0xE74C3C
COLOR_DEFENDER_AHEAD = 0x3498DB
COLOR_TIED           = 0xF1C40F
COLOR_MATCH_OVER     = 0x2ECC71
COLOR_LOBBY          = 0x9B59B6
COLOR_TOSS           = 0xE67E22

# ── Score bar ────────────────────────────────────────────────────────────────
_BAR_FILLED = "🟥"
_BAR_EMPTY  = "⬛"


def build_score_bar(score: int, bar_max: int = AUTO_WIN_SCORE, bar_length: int = BAR_LENGTH) -> str:
    """Return an emoji progress bar for the given score."""
    filled = min(bar_length, int((score / bar_max) * bar_length))
    return _BAR_FILLED * filled + _BAR_EMPTY * (bar_length - filled)
