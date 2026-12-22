// "About JuSpeakUp": click the name at the top left. What runs, where your data lives, and the
// only times the app goes online. Built from the live status, so it describes this computer.
"use strict";

const ENGINES = {
  "parakeet-v2": ["NVIDIA Parakeet TDT 0.6B v2", "CC-BY-4.0", "English"],
  "parakeet-v3": ["NVIDIA Parakeet TDT 0.6B v3", "CC-BY-4.0", "25 European languages"],
  "qwen3-asr": ["Qwen3-ASR 0.6B", "Apache-2.0", "many languages"],
  "whisper-turbo": ["OpenAI Whisper large-v3-turbo", "MIT", "99 languages"],
};

async function openAbout() {
  const get = (u) => api(u).catch(() => null);
  const [st, ai, voice] = await Promise.all([get("/api/status"), get("/api/ai/status"), get("/api/voice")]);
  const eng = ENGINES[st?.engine] || [st?.engine || "the speech model", "", ""];
  const row = (what, name, detail) => `<tr><th>${what}</th><td><b>${name}</b><span>${detail}</span></td></tr>`;
  openOverlay(`<div class="panel about" role="dialog" aria-label="About JuSpeakUp">
    <h3><span style="display:flex;gap:10px;align-items:center"><span data-ju></span>About JuSpeakUp</span><button class="icon-btn" data-close aria-label="Close">${ic("x")}</button></h3>
    <p class="about-lead">Ju turns what you say into text and keeps it searchable. Everything, including the AI, runs on this computer. Nothing you say, type or record is sent anywhere.</p>

    <h4>What runs on this computer</h4>
    <table class="about-t">
      ${row("Hearing you", esc(eng[0]), `${eng[2] ? esc(eng[2]) + ", " : ""}${eng[1] ? esc(eng[1]) + " licence, " : ""}run by sherpa-onnx on your processor`)}
      ${ai?.ok ? row("Answers and summaries", esc(ai.model), "a small language model, run by Ollama on this computer (127.0.0.1, which never leaves the machine)")
        : row("Answers and summaries", "Off", "turn on the local AI to ask Ju questions and summarize; it also runs only on this computer")}
      ${ai?.ok ? row("Search by meaning", esc(ai.embed_model), "finds recordings that say the same thing in other words; also through Ollama on this computer") : ""}
      ${row("Ju's voice", voice?.ready ? "Kokoro-82M" : "Off", voice?.ready ? "Apache-2.0 licence, run by sherpa-onnx on this computer" : "turn it on in Settings to hear Ju answer out loud")}
    </table>

    <h4>Where your recordings are</h4>
    <p>In plain files you own, in <code>${esc(st?.vault || "your VoiceVault folder")}</code>: audio (.opus), the text (.md) and details (.json), one set per recording.
      The search index is kept next to them. You can back the folder up, move it, or open the text in any editor.</p>

    <h4>The only times JuSpeakUp goes online</h4>
    <ul class="about-net">
      <li><b>Downloading a model, once.</b> The speech model and voice come from Hugging Face; the AI models from Ollama. Only model files come down; nothing about you goes up.</li>
      <li><b>Checking for updates, once a day.</b> It asks GitHub for the latest version number. Nothing else is sent.</li>
      <li><b>Your phone, if you turn it on.</b> Phone and computer talk directly over your own Wi-Fi, with a private key in the link.</li>
    </ul>
    <p class="private">${ic("lock-simple")} No account, no API keys, no tracking, no ads. Your recordings, questions and answers never leave this computer.</p>

    <h4>How a question is answered</h4>
    <p>When you ask Ju something, it searches your own recordings for the most relevant passages, then the local AI writes a short answer using only those, with numbers that point to the exact recording.
      If nothing in your recordings covers it, Ju says so rather than guessing.</p>

    <button class="btn" id="aboutProblem">Report a problem</button>
    <p class="about-foot">Version ${esc(st?.version || "")}. Free and open source (MIT):
      <a href="https://github.com/KaunteyAcharya/just-speak-up" target="_blank" rel="noopener">source code and licences</a></p>
  </div>`, true);
  $("#aboutProblem").onclick = () => window.openProblem();
}

const brand = document.querySelector(".brand");
if (brand) {
  brand.setAttribute("role", "button");
  brand.tabIndex = 0;
  brand.title = "About JuSpeakUp: what runs and where your data stays";
  brand.addEventListener("click", openAbout);
  brand.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openAbout(); } });
}
window.openAbout = openAbout;
