"""Natural voice conversation through the Gemini Live API.

The browser talks to our server, and the server talks to Gemini, so the API key never leaves the server.
The engine stays in charge of phases, timing, questions and scoring: the voice model only speaks the lines the app
gives it, listens, and calls `answer_complete` when the candidate has finished an answer.

Browser <-> server on /ws/interview:
  binary up    mic audio, 16 kHz mono PCM16          binary down   interviewer audio, 24 kHz mono PCM16
  JSON down    the usual engine messages (marked "spoken") plus heard / caption / interrupted / turn_complete / live_off
"""
import asyncio
import base64
import copy
import json
import re

from fastapi import WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import WebSocketException

from interviewer import engine
from interviewer.config import get_settings

URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
VOICES = {"Neha": "Aoede", "Rahul": "Puck"}
NO_RESUME = re.compile(r"(don'?t|do not) have|no resume|not (right )?now|skip|without (it|a resume)", re.I)
TOOL = {"functionDeclarations": [{
    "name": "answer_complete",
    "description": "Call this when the candidate has finished answering the current question. It returns the next line to say.",
    "parameters": {"type": "OBJECT", "properties": {
        "summary": {"type": "STRING", "description": "What the candidate answered, in their words, briefly."}}},
}]}


def available() -> bool:
    s = get_settings()
    return bool(s.gemini_api_key.strip() and s.gemini_live_model.strip())


def instruction(state: dict) -> str:
    return (
        f"You are {state['interviewer']}, a cheerful, friendly interview coach who runs a software engineering "
        f"practice interview with {state['candidate']}. Speak only simple English, with energy and a light joke now and "
        "then, but keep the questions serious and your turns short.\n"
        "The app runs the interview. A message starting with [APP] comes from the app, not the candidate: say its line "
        "naturally and do not change what it asks.\n"
        "When the candidate has finished an answer, call answer_complete, then say the returned say_next line. "
        "Do not call it while they are still thinking, or when they only ask you to repeat or wait; handle that yourself.\n"
        "Never invent your own interview questions, never give away answers and never mention scores."
    )


def setup_message(state: dict, handle: str | None = None) -> dict:
    return {"setup": {
        "model": f"models/{get_settings().gemini_live_model}",
        "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
            "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOICES.get(state["interviewer"], "Aoede")}}}},
        "systemInstruction": {"parts": [{"text": instruction(state)}]},
        "tools": [TOOL],
        "inputAudioTranscription": {},
        "outputAudioTranscription": {},
        "contextWindowCompression": {"slidingWindow": {}},
        "sessionResumption": {"handle": handle} if handle else {},
    }}


async def open_gemini(state: dict, handle: str | None = None):
    """A ready Live connection. The key goes in a header so it never shows up in a URL or an error message."""
    gem = await ws_connect(URL, additional_headers={"x-goog-api-key": get_settings().gemini_api_key.strip()},
                           max_size=None, open_timeout=15)
    try:
        await gem.send(json.dumps(setup_message(state, handle)))
        first = json.loads(await asyncio.wait_for(gem.recv(), 15))
        if "setupComplete" not in first:
            raise ValueError("no setupComplete")
    except BaseException:
        await gem.close()
        raise
    return gem


def _line(msgs: list[dict]) -> str:
    return " ".join(m["text"] for m in msgs if m["type"] in ("say", "question", "request_resume"))


class Bridge:
    def __init__(self, ws, state, save, load_resume, finish):
        """save(state), load_resume(resume_id) -> text | None, finish(state, scorecard) are provided by main."""
        self.ws, self.state, self.save, self.load_resume, self.finish = ws, state, save, load_resume, finish
        self.gem = None
        self.handle = None
        self.heard = ""          # what the candidate has said since the last question
        self.ended = False       # End was pressed: whatever is still running is thrown away
        self.card = None         # final scorecard, sent after the goodbye has been spoken
        self.voiced = False      # audio heard from the model since the scorecard became ready
        self.lock = asyncio.Lock()
        self.tasks: set[asyncio.Task] = set()

    async def run(self, opening: list[dict]) -> str:
        """Returns "done" (scorecard sent), "closed" (browser left) or "fallback" (carry on in text mode)."""
        try:
            self.gem = await open_gemini(self.state)
        except (OSError, ValueError, WebSocketException, asyncio.TimeoutError):
            await self.off("The live voice could not start")
            await self.show(opening, spoken=False)
            return "fallback"
        await self.show(opening)
        await self.say(_line(opening))
        browser, model = asyncio.create_task(self.from_browser()), asyncio.create_task(self.from_model())
        try:
            done, _ = await asyncio.wait({browser, model}, return_when=asyncio.FIRST_COMPLETED)
            return done.pop().result()
        finally:
            for t in (browser, model, *self.tasks):
                t.cancel()
            await self.gem.close()

    async def off(self, reason: str):
        await self.ws.send_json({"type": "live_off", "text": reason})

    async def show(self, msgs, spoken=True):
        for m in msgs:
            if m["type"] != "scorecard":
                await self.ws.send_json({**m, "spoken": True} if spoken else m)

    async def say(self, line: str):
        await self.gem.send(json.dumps({"realtimeInput": {"text": f"[APP] Say this now: {line}"}}))

    async def step(self, fn, *args) -> str:
        """Runs one engine step, shows its messages and returns the line to be spoken."""
        async with self.lock:
            if self.ended or self.state["done"]:
                return ""
            await self.ws.send_json({"type": "thinking"})
            draft = copy.deepcopy(self.state)
            msgs = await run_in_threadpool(fn, draft, *args)
            if self.ended:
                return ""
            self.state.clear()
            self.state.update(draft)
            self.heard = ""
            self.save(self.state)
            await self.show(msgs)
            if card := next((m for m in msgs if m["type"] == "scorecard"), None):
                self.card, self.voiced = card, False
                if _line(msgs):
                    self.spawn(self.complete_later())
                else:
                    await self.complete()
            return _line(msgs)

    async def complete_later(self, seconds: float = 20):
        """In case the goodbye is never spoken."""
        await asyncio.sleep(seconds)
        await self.complete()

    async def complete(self):
        card, self.card = self.card, None
        if card:
            await self.ws.send_json(card)
            await self.finish(self.state, card["data"])

    async def tool(self, call: dict):
        current = (self.state["current"] or {}).get("kind")
        await asyncio.sleep(0.4)  # the last words of the transcription can arrive after the tool call
        answer = self.heard.strip() or str((call.get("args") or {}).get("summary") or "").strip()
        if self.state["done"]:
            result = {"note": "The interview is over."}
        elif current == "resume_request" and not NO_RESUME.search(answer):
            result = {"note": "Wait: the candidate shares the resume in the chat panel. Ask them to do that, or to say they don't have one."}
        elif not answer:
            result = {"note": "No answer was heard yet. Wait for the candidate."}
        else:
            if current == "resume_request":
                line = await self.step(engine.provide_resume, None)
            else:
                line = await self.step(engine.answer, answer)
            result = {"say_next": line}
        await self.gem.send(json.dumps({"toolResponse": {"functionResponses": [
            {"id": call.get("id"), "name": call.get("name"), "response": result}]}}))

    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def command(self, msg: dict):
        """Buttons and typed text still work during a live conversation."""
        kind = msg.get("type")
        if kind == "answer":
            text = str(msg.get("text", "")).strip()
            line = await self.step(engine.answer, text) if text else ""
        elif kind == "skip":
            line = await self.step(engine.skip)
        elif kind == "resume_ready":
            line = await self.step(engine.provide_resume, self.load_resume(msg.get("resume_id")))
        else:
            return
        if line:
            await self.say(line)

    async def from_browser(self) -> str:
        try:
            while True:
                packet = await self.ws.receive()
                if packet["type"] == "websocket.disconnect":
                    return "closed"
                if packet.get("bytes"):
                    audio = base64.b64encode(packet["bytes"][:64000]).decode()
                    try:
                        await self.gem.send(json.dumps({"realtimeInput": {"audio": {
                            "data": audio, "mimeType": "audio/pcm;rate=16000"}}}))
                    except WebSocketException:
                        pass  # from_model notices and reconnects
                elif packet.get("text"):
                    msg = json.loads(packet["text"])
                    if msg.get("type") == "end":  # stop talking and close the voice session now
                        self.ended = True
                        if not self.card:
                            self.card = engine.end(self.state)[-1]
                        await self.complete()
                        return "done"
                    self.spawn(self.command(msg))
        except WebSocketDisconnect:
            return "closed"

    async def from_model(self) -> str:
        retries = 0
        while True:
            try:
                msg = json.loads(await self.gem.recv())
            except (WebSocketException, OSError):
                if self.card:
                    await self.complete()
                    return "done"
                retries += 1
                try:
                    if retries > 2 or not self.handle:
                        raise OSError("gave up")
                    self.gem = await open_gemini(self.state, self.handle)  # Live connections end after a while
                    continue
                except (OSError, ValueError, WebSocketException, asyncio.TimeoutError):
                    await self.off("The live voice stopped (the free limit may be used up)")
                    return "fallback"
            update = msg.get("sessionResumptionUpdate") or {}
            if update.get("resumable") and update.get("newHandle"):
                self.handle = update["newHandle"]
            for call in (msg.get("toolCall") or {}).get("functionCalls", []):
                self.spawn(self.tool(call))
            content = msg.get("serverContent") or {}
            if content.get("interrupted"):
                self.voiced = False
                await self.ws.send_json({"type": "interrupted"})
            if text := (content.get("inputTranscription") or {}).get("text"):
                self.heard = (self.heard + text)[-4000:]
                await self.ws.send_json({"type": "heard", "text": self.heard.strip()})
            if text := (content.get("outputTranscription") or {}).get("text"):
                await self.ws.send_json({"type": "caption", "text": text})
            for part in (content.get("modelTurn") or {}).get("parts", []):
                if data := (part.get("inlineData") or {}).get("data"):
                    retries, self.voiced = 0, True
                    await self.ws.send_bytes(base64.b64decode(data))
            if content.get("turnComplete"):
                await self.ws.send_json({"type": "turn_complete"})
                if self.card and self.voiced:  # the goodbye has been said (not just the turn that asked for it)
                    await self.complete()
                    return "done"
