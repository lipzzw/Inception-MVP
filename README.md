# Inception — Assistente Financeiro Pessoal Inteligente (v0.4.0)

O **Inception** é um assistente de finanças pessoais modular desenvolvido em Python que combina **cálculos determinísticos em banco relacional**, **agentes especializados por horizonte temporal**, **escrita conversacional com confirmação explícita** e **memória semântica de médio prazo (RAG)**.

O projeto separa estritamente a matemática financeira exata (executada em Python e SQL) da camada de linguagem natural (LLMs e MCP), evitando alucinações em saldos, parcelas e orçamentos.

---

## Arquitetura do Sistema

```text
Usuário (CLI / Futuro App Mobile)
       │
       ▼
    chat.py  ◄────►  rag/ (Memória de Médio Prazo: 30–90 dias)
       │
       ├──► Leitura Analítica ──► inception/agentes.py ──► inception/analises.py ──► SQLite / PostgreSQL
       │                                  ▲
       │                          servidor_mcp.py (MCP Read-Only)
       │
       └──► Escrita Guardada  ──► tools_escrita.py ──► database_writer.py (Confirmação humana obrigatória)