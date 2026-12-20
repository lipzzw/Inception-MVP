# Inception

**Seu assistente financeiro pessoal multiagente com cálculos determinísticos, memória por sessão e confirmação humana para qualquer alteração no banco.**

![version](https://img.shields.io/badge/version-1.0.0-1a73e8)
![runtime](https://img.shields.io/badge/runtime-FastAPI%20%2B%20Python-009688)
![ai](https://img.shields.io/badge/AI-Gemini%20(google--genai)-4285F4)
![database](https://img.shields.io/badge/database-SQLite-003B57)
![license](https://img.shields.io/badge/license-MIT-8b6914)

Um assistente financeiro conversacional que conecta um PWA leve (tema claro/escuro suave no estilo Google AI Studio) a um backend FastAPI com orquestração multiagente (`@diario`, `@habitos` e `@planejador`). Nenhuma conta é feita "de cabeça" pelo modelo: toda soma e comparação roda em SQL/Python, e toda operação de escrita passa por prévia e confirmação explícita.

---

## Como rodar localmente

```bash
git clone https://github.com/SEU_USUARIO/inception.git && cd inception
python -m pip install fastapi uvicorn pydantic google-genai
python db_setup.py inception.db
```

Defina sua chave da API do Gemini:

```powershell
# Windows (PowerShell)
$env:GEMINI_API_KEY="sua-chave-aqui"
```

```bash
# Linux / macOS
export GEMINI_API_KEY="sua-chave-aqui"
```

Variáveis de ambiente opcionais:
- `INCEPTION_DB_PATH` — caminho do banco SQLite (padrão: `inception.db`)
- `INCEPTION_API_TOKEN` — token Bearer para autenticação da API (vazio para uso local)
- `INCEPTION_CORS_ORIGINS` — origens permitidas (padrão: `*`)

Suba o servidor:

```cmd
python -m uvicorn api:app --reload --host 0.0.0.0 --port 8000
```

Acesse:
- **PWA:** `http://localhost:8000`
- **Health check:** `http://localhost:8000/api/health`
- **Celular (mesma rede Wi-Fi):** `http://<IP_DO_SEU_PC>:8000`

---

## Exemplos de uso

- *"assinaturas: hbo 30, academia 120, internet 150"* → roteia para `@diario` e exibe o cartão **Confirmar / Cancelar** antes de salvar.
- *"se eu assinar hbo 30, academia 120 e internet 150 e ganhar 2000, quanto sobra?"* → roteia para `@planejador` e simula sem gravar no banco.
- *"o que mudou em relação ao mês passado?"* → roteia para `@habitos` e compara os períodos.
- *"tenho algo para vencer?"* → lista apenas pendências (`escopo: pendente`).
- *"apaga tudo"* → pede esclarecimento antes de propor qualquer exclusão.

---

## Architecture

### Overview

```mermaid
flowchart LR
    PWA["PWA (static/)\nHTML/CSS/JS · Light & Dark"] -->|POST /api/chat\nPOST /api/confirmar| API["FastAPI\napi.py"]
    API <-->|historico da sessão| MEM["Estado da Sessão\ngoogle.genai.types"]
    API --> ORQ["Orquestrador\ninception/orquestrador.py"]

    ORQ --> D["@diario\nEscrita + Vencimentos"]
    ORQ --> H["@habitos\nLeitura + Tendências"]
    ORQ --> P["@planejador\nMetas + Simulações"]

    D --> GUARDA["GuardaDeAcoes\nacoes.py (prévia)"]
    GUARDA -->|Confirmar| WRITER["database_writer.py"]
    WRITER --> DB[("SQLite\ninception.db")]

    H --> ANALISES["analises.py\nConsultas determinísticas"]
    P --> ANALISES
    D --> ANALISES
    ANALISES --> DB

    API -.->|opcional| RAG["RAG Manager\nrag/manager.py"]
```

---

### 1. Roteamento da mensagem

O `Orquestrador` avalia regras determinísticas primeiro (prefixo `@agente`, palavras-chave, ações destrutivas) e só recorre ao classificador LLM em caso de empate ou dúvida.

```mermaid
flowchart LR
    U["Mensagem do usuário"] --> R{"Regras determinísticas"}
    R -->|"@diario / @habitos / @planejador"| F["Agente forçado"]
    R -->|"oi / ajuda"| C["Resposta fixa\n(zero tokens)"]
    R -->|"apaga tudo (sem alvo)"| E["Pede esclarecimento"]
    R -->|"Pontuação >= MIN_ROTA"| A["1 a 3 especialistas"]
    R -->|"Dúvida / empate fraco"| L["Classificador LLM"]
    L --> A
    L --> E
```

---

### 2. Escrita segura com confirmação humana

Nenhum agente altera o banco diretamente. Qualquer proposta de escrita fica retida no `GuardaDeAcoes` até o clique em **Confirmar** ou **Cancelar** no PWA.

```mermaid
sequenceDiagram
    participant U as Usuário (PWA)
    participant API as FastAPI (api.py)
    participant D as @diario
    participant G as GuardaDeAcoes
    participant DB as SQLite

    U->>API: "assinaturas: hbo 30, academia 120"
    API->>D: Executa com permissão de escrita
    D->>G: Registra proposta (prévia)
    API-->>U: Resposta + cartão Confirmar / Cancelar
    U->>API: POST /api/confirmar (confirmar: true)
    API->>G: Valida acao_id e executa
    G->>DB: Grava lançamentos
    API-->>U: "Operação confirmada e salva."
```

---

### 3. Consulta determinística (sem conta "de cabeça")

Todas as somas, filtros e comparações mensais são calculados em Python/SQLite. O `verificar_numeros()` ainda confere se o texto final do modelo não inventou nenhum valor monetário ausente nas fontes.

```mermaid
flowchart LR
    A["@habitos / @planejador"] --> T["analises.py"]
    T --> DB[("SQLite\ninception.db")]
    DB -->|Totais exatos| T
    T -->|JSON estruturado| M["Gemini API"]
    M --> V["verificar_numeros()"]
    V -->|Valores conferem| U["Resposta ao usuário"]
```

---

### 4. Memória de conversa (multi-turnos)

O `api.py` mantém o histórico da sessão em `google.genai.types.Content` para resolver confirmações e referências em turnos seguintes.

```mermaid
flowchart LR
    T1["Turno 1: usuário envia dados"] --> H["historico.append(user / model)"]
    H --> T2["Turno 2: 'sim, quero que registre'"]
    T2 --> N["nucleo.py recebe contexto completo"]
    N --> R["Resolve intenção sem pedir tudo de novo"]
```

---

### 5. Simulação sem gravar no banco

Quando o usuário pede uma simulação (ex.: *"se eu assinar... e ganhar 2000, quanto sobra?"*), o `@planejador` calcula e devolve o texto com `RODAPE_SIMULACAO`, deixando claro que nada foi salvo.

```mermaid
flowchart LR
    U["'se eu assinar X e ganhar Y, quanto sobra?'"] --> P["@planejador\n(somente leitura)"]
    P --> CALC["Simulação passo a passo"]
    CALC --> ROD["+ RODAPE_SIMULACAO\n(oferece chamar @diario)"]
    ROD --> OUT["Nenhuma escrita no SQLite"]
```

---

## Links

- [Arquitetura detalhada](ARCHITECTURE.md)
- [Estrutura da API (`/api/health`, `/api/chat`, `/api/confirmar`)](api.py)
- [Orquestrador e regras de roteamento](inception/orquestrador.py)
- [Interface PWA (`static/`)](static/)
- [MIT License](LICENSE)