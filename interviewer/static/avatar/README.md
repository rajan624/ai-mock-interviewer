# Interviewer photos and video loops (optional)

Put these files in this folder to replace the drawn face with a realistic one.
Without them the app shows the animated drawing.

A still portrait (with no talking video) is animated in the browser: lips, jaw and blinking. This uses MediaPipe
Face Landmarker, loaded from jsDelivr and Google's model storage, so it needs internet the first time. The photo
stays in your browser. If it cannot load or finds no face, the plain photo is shown. Use a front-facing portrait
with a closed mouth.

| File | What it is |
|---|---|
| `neha.jpg` or `neha.png` | Still portrait. Used when there is no idle video. |
| `neha_idle.mp4` | Silent loop while listening: blinking, small head movement. |
| `neha_talk.mp4` | Silent loop shown while Neha is speaking. |

- `neha_talk.mp4` needs a still portrait or `neha_idle.mp4` alongside it.
- A second interviewer, Rahul, uses the same names with `rahul` (lowercase). He is offered only if his photo or idle video is here.
- 720p, landscape, face in the centre (the tile crops the edges to fit).
- 5-8 second loops, under 3 MB each, H.264 MP4.
- Use the same person, framing and background in all three, so the switch is not visible.
- Videos play muted. The voice comes from the browser's text-to-speech, so lips will not match words exactly.
- The person **must be AI-generated / fictional**, never a photo or video of a real person.

Reload the page after adding or changing files.
