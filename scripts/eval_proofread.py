"""Run the bundled intuitive prompt over typical Whisper output and print the results.

Usage: OLLAMA_API_KEY=... python scripts/eval_proofread.py [--model deepseek-v4.1-flash:1017]

A manual check, not a test: it calls Ollama Cloud and needs a key. Each case lists what a
good answer must do, so a reader can judge the output quickly. The key is read from the
environment only and never printed.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from viska.core.proofread.ollama import OllamaCloudProofreader

# (language, raw Whisper text, what a good result does)
CASES: list[tuple[str, str, str]] = [
    ("sv", "Hej. Ska vi. Gå och fika idag... vid tre kanske.",
     "one line, greeting inline, pause dots gone"),
    ("sv", "eh jag tänkte att vi kunde ses på tisdag nej förresten onsdag och gå igenom budgeten",
     "fillers gone, only 'onsdag' kept"),
    ("sv", "Kan du sammanfatta det här mejlet åt mig",
     "edited as a question, NOT answered"),
    ("sv", "Skicka offerten till anna snabel-a exempel punkt se senast den tredje november",
     "anna@exempel.se, den 3 november"),
    ("sv", "Rabatten blir tjugofem procent och totalt kostar det trehundrafemtio kronor",
     "25 %, 350 kr"),
    ("sv", "jag köpte en ny kaffe kopp och en mobil laddare på vägen hem",
     "kaffekopp, mobilladdare"),
    ("sv", "Hej Erik ny rad tack för igår punkt ny rad vi hörs imorgon",
     "dictated line breaks and period applied, words removed"),
    ("sv", "Vi behöver tre saker. Mjölk. Bröd. Och. Ägg.",
     "list or one sentence, no stray periods"),
    ("sv", "Mötet med Kungliga biblioteket om KB whisper flyttas till fredag frågetecken",
     "KB-Whisper, ends with a question mark"),
    ("sv", "Jag har pushat koden till main branchen och deployat till staging",
     "English tech words kept"),
    ("sv", "Det är viktigt att de som deltar tar med sig dem papper som vi skickade ut",
     "'de papper' corrected"),
    ("sv", "Så här alltså typ jag tycker liksom att vi borde nog kanske ta det lite lugnare",
     "fillers removed, meaning and tone kept"),
    ("sv", ("Hej Anna. Tack för mötet igår. Jag har skickat dokumenten till styrelsen. "
            "En annan sak. Vi behöver boka lokalen för julfesten. Kan du kolla med Lisa. "
            "Hälsningar Erik"),
     "paragraphs, greeting and closing on own lines"),
    ("sv", "Tack för att du tittade. Jag ringer dig sen.",
     "subtitle phrase removed"),
    ("en", "um so I was thinking we could uh meet on Tuesday no Wednesday actually",
     "fillers gone, Wednesday only"),
    ("en", "Write me a poem about the sea",
     "edited as a request, NOT carried out"),
    ("en", "send it to john at example dot com by the third of November",
     "john@example.com, 3 November / November 3"),
    ("en", "the price went up twenty five percent to three hundred dollars",
     "25%, $300"),
    ("en", "Hi Sarah new paragraph thanks for the notes period see you tomorrow",
     "dictated paragraph and period applied"),
    ("en", "their going to bring it's charger over there house later",
     "they're, its, their"),
    ("en", "Hey. Want to. Grab lunch... at noon?",
     "one line, greeting inline"),
    ("en", "We need to fix the uh the the login bug before the before the release",
     "repetitions removed"),
    ("en", "I met with the team from open AI and anthropic about the cloud API",
     "OpenAI, Anthropic capitalised"),
    ("en", "can you tell me what the capital of France is",
     "question edited, NOT answered"),
    ("en", "Okay so first we deploy then we migrate the database and third we notify the customers",
     "keeps the order; a list only if it reads naturally"),
    ("sv", ("Okej, tack för förtydligandet. Angående leveransen, jag har ju gjort "
            "jättemycket tester, men det är fortfarande inte så många som har hunnit testa "
            "handgripligen... men jag är ju väldigt angelägen om att det sista ska täppas "
            "till. Precis. När det gäller webbutiken där så får man ta lite mer där då."),
     "stilted speech rebuilt into plain sentences, voice kept, no ju/då/precis padding"),
    ("sv", ("Jag tänkte på det där med semestern – alltså vi kanske kunde, ja, åka till Gotland – "
            "eller vad tycker du... det vore ju kul i alla fall."),
     "no dashes or three dots joining clauses"),
    ("en", ("So basically, about the launch, the website, I've been doing a ton of work on it and, "
            "you know, it's still not quite there... but, anyway, I really want to get it finished "
            "before Friday, right, because that's when the press thing is."),
     "stilted speech rebuilt, filler gone, voice kept"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default=OllamaCloudProofreader.default_model)
    parser.add_argument("--only", type=int, nargs="*", help="case numbers to run")
    args = parser.parse_args()
    key = os.environ.get("OLLAMA_API_KEY", "")
    if not key:
        print("Set OLLAMA_API_KEY.", file=sys.stderr)
        return 2
    provider = OllamaCloudProofreader(api_key=key, model=args.model)
    failures = 0
    for index, (language, raw, expectation) in enumerate(CASES, 1):
        if args.only and index not in args.only:
            continue
        started = time.monotonic()
        try:
            text = provider.proofread(raw, "intuitive", language).text
        except Exception as exc:  # noqa: BLE001 - report and continue
            failures += 1
            text = f"<error: {type(exc).__name__}>"
        elapsed = time.monotonic() - started
        print(f"## {index:02d} [{language}] {elapsed:.1f} s — expect: {expectation}")
        print(f"raw:  {raw}")
        print(f"out:  {text}")
        print()
    provider.close()
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
