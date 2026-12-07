// Simli live avatar over WebRTC (peer to peer), following https://docs.simli.com/api-reference/simli-webrtc
// The server creates the session; this page only holds a short-lived token.
const LiveAvatar = (() => {
  let ws = null, pc = null, events = {};

  function stop() {
    const w = ws, p = pc; ws = pc = null;
    if (w) { try { if (w.readyState === 1) w.send("DONE"); } catch (e) {} w.close(); }
    if (p) p.close();
  }

  // Resolves once audio may be sent and the first video frame is on screen.
  function connect({session_token, ice_servers}, video, audio, handlers) {
    stop(); events = handlers || {};
    return new Promise((resolve, reject) => {
      let started = false, playing = false, done = false;
      const fail = why => {
        if (!done) { done = true; clearTimeout(timer); stop(); reject(new Error(why)); }
      };
      const ready = () => { if (!done && started && playing) { done = true; clearTimeout(timer); resolve(); } };
      const timer = setTimeout(() => fail("The live avatar took too long to start"), 20000);
      const peer = pc = new RTCPeerConnection({iceServers: ice_servers});
      peer.addTransceiver("audio", {direction: "recvonly"});
      peer.addTransceiver("video", {direction: "recvonly"});
      peer.ontrack = e => {
        const el = e.track.kind === "video" ? video : audio;
        el.srcObject = new MediaStream([e.track]);
        el.play().catch(() => {});
      };
      video.onplaying = () => { playing = true; ready(); };
      const sock = ws = new WebSocket(`wss://api.simli.ai/compose/webrtc/p2p?session_token=${encodeURIComponent(session_token)}&enableSFU=true`);
      sock.onopen = async () => {
        await peer.setLocalDescription(await peer.createOffer());
        await new Promise(r => {  // send every ICE candidate in one offer
          if (peer.iceGatheringState === "complete") return r();
          peer.onicegatheringstatechange = () => peer.iceGatheringState === "complete" && r();
          setTimeout(r, 2500);
        });
        if (sock.readyState === 1) sock.send(JSON.stringify({type: peer.localDescription.type, sdp: peer.localDescription.sdp}));
      };
      sock.onmessage = async e => {
        const m = String(e.data);
        if (m === "START") { started = true; ready(); }
        else if (m === "SPEAK") events.speaking && events.speaking(true);
        else if (m === "SILENT") events.speaking && events.speaking(false);
        else if (m === "STOP" || /^(ERROR|CLOSING|RATE LIMIT)/.test(m)) {
          if (!done) fail(m); else if (ws === sock) { stop(); events.closed && events.closed(m); }
        } else if (m[0] === "{") {
          const j = JSON.parse(m);
          if (j.type === "answer") await peer.setRemoteDescription(j);
        }
      };
      sock.onclose = () => { if (!done) fail("Connection closed"); else if (ws === sock) { stop(); events.closed && events.closed("Connection closed"); } };
    });
  }

  // 16 kHz mono PCM16; Simli prefers chunks of about 6000 bytes
  function send(bytes) {
    if (!ws || ws.readyState !== 1) throw new Error("Live avatar is not connected");
    for (let i = 0; i < bytes.length; i += 6000) ws.send(bytes.slice(i, i + 6000));
  }
  const skip = () => { if (ws && ws.readyState === 1) ws.send("SKIP"); };
  return {connect, send, skip, stop, get active() { return !!ws && ws.readyState === 1; }};
})();
