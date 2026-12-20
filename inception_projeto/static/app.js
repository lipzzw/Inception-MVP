const chatEl = document.getElementById("chat");
const form = document.getElementById("form");
const input = document.getElementById("input");
const agenteEl = document.getElementById("agente");
const btnToken = document.getElementById("btnToken");
const btnTema = document.getElementById("btnTema");
const metaTheme = document.getElementById("metaTheme");

function aplicarTema(tema) {
  document.documentElement.setAttribute("data-theme", tema);
  localStorage.setItem("inception_tema", tema);
  btnTema.textContent = tema === "dark" ? "☀️" : "🌙";
  if (metaTheme) {
    metaTheme.setAttribute("content", tema === "dark" ? "#131314" : "#f8f9fa");
  }
}

// Inicia com a preferência salva ou claro suave por padrão
aplicarTema(localStorage.getItem("inception_tema") || "light");

btnTema.addEventListener("click", () => {
  const atual = document.documentElement.getAttribute("data-theme");
  aplicarTema(atual === "dark" ? "light" : "dark");
});

const sessionId = localStorage.getItem("inception_sid") || crypto.randomUUID();
localStorage.setItem("inception_sid", sessionId);

function headers() {
  const token = localStorage.getItem("inception_token") || "";
  const h = { "Content-Type": "application/json" };
  if (token) h["Authorization"] = `Bearer ${token}`;
  return h;
}

btnToken.addEventListener("click", () => {
  const atual = localStorage.getItem("inception_token") || "";
  const novo = prompt("Cole seu INCEPTION_API_TOKEN (deixe vazio se local):", atual);
  if (novo !== null) localStorage.setItem("inception_token", novo.trim());
});

document.querySelectorAll(".chip").forEach((b) => {
  b.addEventListener("click", () => {
    input.value = b.dataset.q;
    form.requestSubmit();
  });
});

function addMsg(texto, cls, meta = "", acao = null) {
  const div = document.createElement("div");
  div.className = `msg ${cls}`;
  div.textContent = texto;

  if (meta) {
    const m = document.createElement("div");
    m.className = "meta";
    m.textContent = meta;
    div.appendChild(m);
  }

  if (acao) {
    const card = document.createElement("div");
    card.className = "confirm-card";
    card.textContent = acao.resumo || "Confirmar operação?";
    const actions = document.createElement("div");
    actions.className = "confirm-actions";

    const btnSim = document.createElement("button");
    btnSim.className = "ok";
    btnSim.textContent = "Confirmar";
    btnSim.onclick = () => resolverAcao(acao.id, true, card);

    const btnNao = document.createElement("button");
    btnNao.className = "err";
    btnNao.textContent = "Cancelar";
    btnNao.onclick = () => resolverAcao(acao.id, false, card);

    actions.append(btnSim, btnNao);
    card.appendChild(actions);
    div.appendChild(card);
  }

  chatEl.appendChild(div);
  chatEl.scrollTop = chatEl.scrollHeight;
}

async function resolverAcao(acaoId, confirmar, card) {
  card.querySelectorAll("button").forEach((b) => (b.disabled = true));
  const res = await fetch("/api/confirmar", {
    method: "POST",
    headers: headers(),
    body: JSON.stringify({ session_id: sessionId, acao_id: acaoId, confirmar }),
  });
  const data = await res.json();
  addMsg(
    data.ok
      ? (data.status === "confirmado" ? "Operação confirmada e salva." : data.mensagem)
      : (data.detail?.mensagem || "Erro ao confirmar."),
    "bot"
  );
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const texto = input.value.trim();
  if (!texto) return;
  input.value = "";
  addMsg(texto, "user");

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: headers(),
      body: JSON.stringify({
        session_id: sessionId,
        mensagem: texto,
        agente: agenteEl.value,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      addMsg(data.detail?.mensagem || "Erro na requisição.", "bot");
      return;
    }
    const meta = (data.agentes_usados || []).join(", ");
    addMsg(data.resposta, "bot", meta, data.acao_pendente || null);
  } catch {
    addMsg("Sem conexão com a API.", "bot");
  }
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
