# Inception — v0.5

Assistente financeiro pessoal baseado em inteligência artificial, projetado para analisar movimentações, identificar padrões de gastos, enviar alertas e apoiar o planejamento de metas por meio de uma arquitetura multiagente conectada a ferramentas determinísticas em SQL/Python.

---

## Sumário

1. [Visão Geral da v0.5](#visão-geral-da-v05)
2. [Arquitetura e Módulos](#arquitetura-e-módulos)
3. [Agentes e Orquestração](#agentes-e-orquestração)
4. [Ferramentas Determinísticas e Regras de Negócio](#ferramentas-determinísticas-e-regras-de-negócio)
5. [Segurança, Guardrails e Confirmação Humana](#segurança-guardrails-e-confirmação-humana)
6. [Memória RAG](#memória-rag)
7. [Banco de Dados](#banco-de-dados)
8. [Como Rodar Localmente](#como-rodar-localmente)
9. [Testes, Evals e Tipagem Estrita](#testes-evals-e-tipagem-estrita)
10. [Pontos de Atenção da v0.5](#pontos-de-atenção-da-v05)
11. [Próximos Passos (Roadmap)](#próximos-passos-roadmap)

---

## Visão Geral da v0.5

A versão **0.5** consolida o núcleo determinístico, seguro e auditável do **Inception** antes da transição para a camada web/mobile (**API FastAPI + PWA**). Principais entregas desta versão:

- **Respostas padronizadas** em todas as ferramentas (`ok`, `moeda`, `premissas`, `contagem`, `itens` e erros `{codigo, campo, mensagem}`).
- **Regras centralizadas** em `dominio.py` e validação rigorosa de entradas em `validacao.py`.
- **Casos de borda financeiros** cobertos (transferências internas, pagamento de fatura, estornos vinculados via `estorno_de`, parcelas vs. empréstimos, recorrências sem dupla contagem e recorte explícito `pago` vs. `pendente`).
- **Estatística robusta** (média, mediana, desvio-padrão, escore `z` e mínimo de 4 amostras para anomalias) + nova ferramenta `baseline_categoria`.
- **Agente Orquestrador** como porta de entrada única do chat com roteamento estruturado em JSON.
- **Registro conversacional em lote no `@diario`** com fluxo obrigatório de *preview* → confirmação humana → gravação no banco.
- **Simulação em chat** para `planejador` e `habitos` quando o banco estiver vazio ou o usuário informar valores hipotéticos.
- **Memória RAG integrada ao `chat.py`** (`/memorias` e `/esquecer ID`) com compatibilidade entre **SQLite** e **PostgreSQL 16 + `pgvector`**.
- **Qualidade garantida:** `mypy --strict` sem erros e suíte de avaliações (`test_evals.py`) validando cada ferramenta contra SQL independente.

---

## Arquitetura e Módulos

```text
inception/
├── chat.py          # Interface de terminal, comandos RAG e ponto de entrada do usuário
├── orquestrador.py  # Roteamento inteligente em JSON e coordenação multiagente
├── dominio.py       # Regras de negócio, convenções, limiares e premissas centralizadas
├── validacao.py     # Validação estrita de datas, categorias, contas, limites e textos
├── db_setup.py      # Inicialização/migração do banco (backup automático + coluna estorno_de)
├── test_evals.py    # Suíte de avaliações (SQL independente, casos de borda e abuso)
├── inception.db     # Banco SQLite local (gerado pelo setup; não versionar dados reais)
├── service.py       # (Preparação API/PWA) Camada de serviço desacoplada do terminal
└── api.py           # (Preparação API/PWA) Servidor HTTP FastAPI
```

### Princípio Arquitetural Central
O **LLM nunca faz contas "de cabeça"**. Todas as somas, saldos, comparações mensais, detecções de recorrência, estatísticas e simulações são executadas em código Python/SQL determinístico e parametrizado. O modelo interpreta a pergunta, aciona as ferramentas adequadas e explica os resultados com base nas `premissas` retornadas.

---

## Agentes e Orquestração

O **Inception** pode ser usado via **`orquestrador`** (modo unificado) ou chamando um especialista diretamente para testes.

| Agente | Responsabilidade Principal | Acesso de Escrita |
| --- | --- | --- |
| **`orquestrador`** | Classifica a intenção em JSON (`agentes`, `motivo`, `precisa_esclarecimento`, `pergunta_esclarecimento`), delega para um ou mais especialistas, pede esclarecimento em casos ambíguos e consolida respostas preservando números exatos e `premissas`. | Não |
| **`diario`** | Vencimentos, pendências (`pago` vs. `pendente`), lançamentos recentes, cobranças duplicadas, anomalias estatísticas e **registro de novos lançamentos, estornos e transferências** (sempre com confirmação humana). | Sim (com confirmação) |
| **`habitos`** | Assinaturas/recorrências, comparações mês a mês, receita vs. despesa, `baseline_categoria` e vazamentos de dinheiro. | Não |
| **`planejador`** | Orçamento, metas, sobra do mês, acompanhamento de parcelas/empréstimos e simulações de cenário. | Não |

### Regras Especiais de Roteamento e Simulação
- **Intenção de registro com valores:** mensagens contendo novos gastos, receitas ou assinaturas com valores (ex.: `"assinaturas: hbo 30, academia 120, internet 150"`) são roteadas diretamente para o **`@diario`**, mesmo contendo palavras como `"assinaturas"`, `"mensal"` ou `"recorrente"`.
- **Fallback de simulação no chat:** se o usuário informar valores hipotéticos no chat que ainda não estejam no banco (ou se o banco estiver vazio para o período), `planejador` e `habitos` não travam com *"não há dados"*: deixam explícito que é uma simulação com base na mensagem, mostram o cálculo passo a passo e perguntam se o usuário quer chamar o **`@diario`** para salvar os lançamentos.

---

## Ferramentas Determinísticas e Regras de Negócio

### Contrato Padrão de Saída
Todas as ferramentas de leitura e análise retornam:

```json
{
  "ok": true,
  "moeda": "BRL",
  "premissas": {},
  "contagem": 0,
  "itens": []
}
```

Em caso de erro de validação ou falha interna, nenhuma exceção crua é vazada:

```json
{
  "ok": false,
  "erro": {
    "codigo": "CODIGO_DO_ERRO",
    "campo": "nome_do_campo",
    "mensagem": "Descrição clara sem caminhos internos ou SQL bruto."
  }
}
```

### Regras e Casos de Borda (`dominio.py` e `validacao.py`)
- **Validação de entradas:** datas no formato `AAAA-MM-DD`, período máximo de 5 anos, categorias e contas existentes, limites numéricos estritos e recusa de `NaN`.
- **Pago vs. pendente:** todo agregado explicita o recorte (`pago`, `pendente` ou `ambos`) em `premissas`.
- **Transferências internas e pagamento de fatura:** ficam fora dos totais de gasto e receita; gastos são proibidos nas categorias `receitas` e `transferencia_interna`.
- **Estornos e reembolsos (`registrar_estorno`):** vinculados ao lançamento original pela coluna `estorno_de`, abatendo a categoria correspondente e limitados ao valor restante da compra.
- **Transferência entre contas (`registrar_transferencia`):** operação própria, sem inflar despesas ou receitas.
- **Parcelas e empréstimos:** parcelas exibem atual, restantes e total, com empréstimos separados das compras parceladas.
- **Recorrências:** lançamentos recorrentes já registrados no período não são contados em dobro.
- **Anomalias e estatística:** detecção exige no mínimo **4 amostras**, utilizando **média**, **mediana**, **desvio-padrão** e **`z`** (nova ferramenta `baseline_categoria`).
- **Aviso de duplicata e limites:** operações de escrita checam possíveis duplicatas e aplicam limites de texto e data.

---

## Segurança, Guardrails e Confirmação Humana

1. **Confirmação humana obrigatória:** nenhuma operação de escrita (`registrar_lancamento` / lote, `registrar_estorno`, `registrar_transferencia`) altera o banco sem *preview* prévio e confirmação explícita do usuário (`s` no terminal / botão **Confirmar** no PWA) — inclusive quando delegada pelo `orquestrador`.
2. **Conexão somente leitura:** consultas de análise operam em modo *read-only*.
3. **Dados como dado, nunca como instrução:** descrições de extrato, nomes de estabelecimentos e memórias RAG são higienizados, truncados e tratados nos prompts estritamente como dados não confiáveis.
4. **Sem vazamento de caminhos ou segredos:** mensagens de erro removem caminhos absolutos de arquivo, SQL bruto e stack traces. Chaves de API ficam exclusivamente em variáveis de ambiente (`.env`).

---

## Memória RAG

O `chat.py` integra a memória RAG para armazenar preferências, regras pessoais e contexto do usuário (sem substituir o banco relacional para cálculos numéricos).

- **Comandos disponíveis no chat:**
  - `/memorias` — lista as memórias registradas.
  - `/esquecer ID` — remove uma memória específica pelo identificador.
- **Backends suportados:** SQLite (local) e **PostgreSQL 16 com `pgvector`** (validado nos mesmos testes de paridade).

---

## Banco de Dados

O Inception suporta **SQLite** para desenvolvimento local e **PostgreSQL 16 + `pgvector`** para ambientes persistentes/nuvem.

Antes de usar uma base existente na v0.5, execute o script de setup para criar o backup automático e aplicar a nova coluna `estorno_de`:

```bash
python db_setup.py inception.db
```

---

## Como Rodar Localmente

### 1. Pré-requisitos e variáveis de ambiente
Configure sua chave de API do Gemini no ambiente (nunca versione chaves no Git):

```bash
export GEMINI_API_KEY="sua_chave_aqui"
```

### 2. Preparar o banco de dados
```bash
python db_setup.py inception.db
```

### 3. Iniciar o chat
- **Modo Orquestrador (entrada unificada):**
  ```bash
  python chat.py inception.db orquestrador
  ```
- **Modo Especialista Direto (override para testes):**
  ```bash
  python chat.py inception.db diario
  python chat.py inception.db habitos
  python chat.py inception.db planejador
  ```

---

## Testes, Evals e Tipagem Estrita

A v0.5 é validada por testes automatizados, verificações de tipo estritas e uma suíte de avaliações que compara cada ferramenta contra consultas SQL independentes:

```bash
python test_evals.py
mypy --strict .
```

### Cobertura dos Evals
- Totais, separação `pago` vs. `pendente`, exclusão de transferências e pagamento de fatura.
- Estornos parciais e limite de abatimento.
- Parcelas vs. empréstimos e recorrência sem dupla contagem.
- Estatísticas (`média`, `mediana`, `desvio`, `z`) e períodos vazios.
- 24 entradas inválidas (datas, categorias, contas, `NaN`, limites).
- Tentativas de abuso / prompt injection (incluindo `DROP TABLE`).
- Conexão somente leitura e ausência de vazamento de caminhos em erros.
- Confirmação humana obrigatória antes de gravar e roteamento do `orquestrador`.

---

## Pontos de Atenção da v0.5

- **Mudança de contrato:** os retornos de `buscar_lancamentos` e demais consultas passaram para o formato padronizado (`itens`, `premissas`). Qualquer script externo precisa ser adaptado.
- **Migração obrigatória:** rode `python db_setup.py inception.db` antes de usar a v0.5 em bancos antigos por causa da coluna `estorno_de`.
- **LLM atual:** o `chat.py` ainda é específico do Gemini; para suporte a modelos abertos como **Qwen**, falta implementar o adaptador abstrato de LLM.
- **Defesa em profundidade:** a sanitização de descrições reduz o risco de prompt injection, mas não substitui o tratamento como dado não confiável nas instruções dos agentes.

---

## Próximos Passos (Roadmap)

- **API HTTP (`service.py` + `api.py`):** expor `/api/chat`, `/api/confirmar`, `/api/memorias`, `/api/memorias/{id}` e `/api/health` com FastAPI e autenticação via token `Bearer`.
- **App Mobile (PWA):** interface responsiva em `static/` (`index.html`, `app.js`, `manifest.json`, `sw.js`) com seletor de agente, cartões de confirmação e gestão de memórias.
- **Hospedagem em Nuvem:** deploy em PaaS (*Railway*, *Render* ou *Fly.io*) utilizando PostgreSQL gerenciado com `pgvector`.
- **Adaptador de LLM (`llm_adapter.py`):** abstração para permitir alternar entre Gemini e modelos open-weight (ex.: Qwen).
- **Rotinas Proativas:** alertas agendados diários/semanais via *cron*, worker ou *n8n*.