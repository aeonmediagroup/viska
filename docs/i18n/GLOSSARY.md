# Viska UI glossary

Shared terminology for the interface translations in `src/viska/data/i18n/`.
English is the source language; Swedish (`sv`) is the reference for intent.
Translate from the English, use the same word for the same concept everywhere,
and keep the tone short, friendly and matter-of-fact.

## Rules

| Language | File | Address | Notes |
|----------|------|---------|-------|
| Swedish | `viska_sv.ts` | du | reference |
| German | `viska_de.ts` | du (informal, never "Sie") | modern app tone |
| Spanish | `viska_es.ts` | tú | neutral Latin-American/Castilian wording |
| French | `viska_fr.ts` | vous | |
| Brazilian Portuguese | `viska_pt_BR.ts` | você | Brazilian spelling and vocabulary |

Never translate:

- Product and technology names: Viska, Viska Voice, Viska Server, Viska Brev,
  Whisper, KB-Whisper, Cohere Transcribe 2, Ollama, Ollama Cloud, OpenRouter,
  DeepSeek, Gemma, Tailscale, Metal, CUDA, Vulkan, FFmpeg, Markdown, SRT, VTT.
- Key names (⌘, Ctrl, Shift, Alt, Enter, Esc), file extensions, commands, paths.
- The Command key follows Apple's own name for it in each language: sv "Kommando", de "Befehlstaste", es "Comando" (feminine with "tecla": "la tecla Comando izquierda"), fr "Commande", pt_BR "Command". Other key names stay as above.
- Double-tap on a keyboard key is a press, not a touch: de "doppelt drücken", es "pulsar dos veces / doble pulsación", fr "double appui", pt_BR "pressionar duas vezes".
- "Get started" on the welcome button means start using the app: de "Loslegen", es "Empezar", fr "Commencer", pt_BR "Começar".
- Mode names are proper names: write "Intuitiv / Intuitivo / Intuitif" as the mode, not as a loose adjective.
- Placeholders (`%1`, `%2`, `%n`, `%L1`, ...), HTML tags, `&` mnemonics and
  line breaks are kept exactly as in the source.
- Use the language's own typographic quotes and keep the source's ellipsis
  character (`…`) and dashes.

## Terms

| English | Swedish (reference) | German | Spanish | French | Brazilian Portuguese |
|---------|---------------------|--------|---------|--------|----------------------|
| dictation (the feature; to dictate) | diktering (diktera) | Diktat (diktieren) | dictado (dictar) | dictée (dicter) | ditado (ditar) |
| to transcribe / transcription | transkribera / transkribering | transkribieren / Transkription | transcribir / transcripción | transcrire / transcription | transcrever / transcrição |
| transcript (the text result) | utskrift | Transkript | transcripción | transcription | transcrição |
| proofreading (to proofread) | korrekturläsning (korrekturläsa) | Korrekturlesen (korrekturlesen) | corrección (corregir) | relecture (relire) | revisão (revisar) |
| Grammar (proofreading mode) | Grammatik | Grammatik | Gramática | Grammaire | Gramática |
| Intuitive (proofreading mode) | Intuitiv | Intuitiv | Intuitivo | Intuitif | Intuitivo |
| Remote GPU | Fjärr-GPU | Remote-GPU | GPU remota | GPU distant | GPU remota |
| host (the computer sharing its GPU) | värd | Host | host | hôte | host |
| host mode | värdläge | Host-Modus | modo host | mode hôte | modo host |
| meeting | möte | Meeting | reunión | réunion | reunião |
| meeting transcript | mötesutskrift | Meeting-Transkript | transcripción de la reunión | transcription de la réunion | transcrição da reunião |
| speaker(s) (a person talking) | talare | Sprecher | hablante(s) | intervenant(s) | falante(s) |
| speech model | taligenkänningsmodell / talmodell | Spracherkennungsmodell | modelo de voz | modèle vocal | modelo de voz |
| language rotation (cycling dictation languages) | språkväxling | Sprachwechsel | rotación de idiomas | rotation des langues | alternância de idiomas |
| replacements | ersättningar | Ersetzungen | reemplazos | remplacements | substituições |
| names and terms | namn och termer | Namen und Begriffe | nombres y términos | noms et termes | nomes e termos |
| spoken punctuation | talade skiljetecken | Gesprochene Satzzeichen | puntuación hablada | ponctuation dictée | pontuação falada |
| push-to-talk | tryck-och-tala | Push-to-Talk | pulsar para hablar | appuyer pour parler | pressionar para falar |
| double-press (a key twice) | dubbeltryck | doppelt drücken | doble pulsación | double appui | pressionar duas vezes |
| double-tap | dubbeltryck | doppelt drücken | doble pulsación | double appui | pressionar duas vezes |
| cloud | moln | Cloud | nube | cloud | nuvem |
| cloud provider | molnleverantör | Cloud-Anbieter | proveedor en la nube | fournisseur cloud | provedor de nuvem |
| local (on this computer) | lokal | lokal | local | local | local |
| history | historik | Verlauf | historial | historique | histórico |
| recent segments | senaste segment | Letzte Segmente | segmentos recientes | segments récents | segmentos recentes |
| settings | inställningar | Einstellungen | ajustes | réglages | configurações |
| microphone | mikrofon | Mikrofon | micrófono | microphone | microfone |
| clipboard | urklipp | Zwischenablage | portapapeles | presse-papiers | área de transferência |
| shortcut / hotkey | kortkommando | Tastenkürzel | atajo de teclado | raccourci clavier | atalho de teclado |
| token (access token) | token | Token | token | jeton | token |
| download (verb) | hämta | herunterladen | descargar | télécharger | baixar |
| setup guide | installationsguide | Einrichtungsassistent | asistente de configuración | assistant de configuration | assistente de configuração |

## Notes

- *Grammar* and *Intuitive* are the names of the two proofreading levels, always
  shown as proper mode names (capitalised, no article). Keep them consistent with
  the table in every place they appear.
- Swedish has two near-synonyms for speech model; the other languages use one
  term only.
- Where English uses "host" for a computer (Viska host), the Romance languages
  keep the loanword *host* in Spanish and Portuguese and use *hôte* in French.
