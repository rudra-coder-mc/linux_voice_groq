"""Single source of truth for Groq Whisper models, AI polish models, and styles."""

WHISPER_MODELS: list[str] = [
    "whisper-large-v3-turbo",
    "whisper-large-v3",
    "distil-whisper-large-v3-en",
]

POLISH_MODELS: list[str] = [
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
]

POLISH_STYLE_OPTIONS: list[tuple[str, str]] = [
    ("clean", "Smart Clean (fix fillers & self-corrections)"),
    ("format", "Format & Lists (structure clearly)"),
    ("rewrite", "Polish & Improve (smoother sentences)"),
]

POLISH_STYLE_PROMPTS: dict[str, str] = {
    "clean": (
        "Remove filler words (um, uh, ah, er, like, you know, basically) and accidental stutters or false starts. "
        "Resolve self-corrections (for example, 'sorry', 'no wait', 'actually', 'not that', 'scratch that') by keeping only the intended final wording. "
        "Fix grammar, punctuation, capitalization, and obvious speech-to-text mistakes while keeping the speaker's natural voice and full meaning. "
        "If the speaker clearly dictates a list (bullet points, numbered steps, first/second/third), format it cleanly with line breaks and bullets or numbers."
    ),
    "format": (
        "Remove filler words, stutters, and self-corrections, keeping only the intended final wording. "
        "Fix grammar, punctuation, capitalization, and obvious speech-to-text mistakes. "
        "Prioritize clean readability: break longer dictations into short paragraphs, and convert enumerated items or steps into clean Markdown bullet points or numbered lists."
    ),
    "rewrite": (
        "Remove filler words, stutters, and self-corrections, keeping only the intended final meaning. "
        "Fix grammar, punctuation, capitalization, and obvious speech-to-text mistakes. "
        "Lightly tighten and polish awkward spoken phrasing so the result reads smoothly and naturally, without inventing new information or dropping real details. "
        "Format spoken lists cleanly with line breaks and bullets or numbers."
    ),
}
