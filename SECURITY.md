# Security — Inception v1.0

Este documento descreve o modelo de segurança atual do **Inception v1.0**, como os segredos e dados financeiros são protegidos, o que ainda não está implementado e como reportar vulnerabilidades.

---

## Modelo de acesso atual (v1.0)

- **Modo single-user / local-first:** a v1.0 foi projetada para uso pessoal local (ou em rede local confiável), utilizando um banco SQLite (`inception.db`).
- **Autenticação opcional via Bearer Token (`INCEPTION_API_TOKEN`):** quando definida no ambiente, a API exige o envio do token no header `Authorization: Bearer <token>`. Em ambiente local com a variável vazia, a API roda sem exigir token.
- **Confirmação humana obrigatória (`GuardaDeAcoes`):** nenhum agente (`@diario`, `@habitos`, `@planejador`) altera o banco diretamente. Toda operação de escrita gera uma prévia e fica retida em `acoes.py` até a confirmação explícita (`POST /api/confirmar` com `confirmar: true`).
- **Cálculos determinísticos e prevenção de alucinação:** todas as somas, filtros e comparações rodam em Python/SQLite (`inception/analises.py`), e `verificar_numeros()` confere se a resposta final do modelo não inventou valores monetários ausentes nas fontes.
- **Isolamento de segredos:** chaves e dados sensíveis nunca devem ser versionados no Git. As variáveis `GEMINI_API_KEY`, `INCEPTION_API_TOKEN` e o arquivo `inception.db` devem permanecer apenas no ambiente local (`.env` / variáveis de ambiente do sistema) e listados no `.gitignore`.
- **Memória por sessão:** o histórico da conversa (`google.genai.types.Content`) é mantido em memória na sessão atual para resolver fluxos multi-turnos sem vazar detalhes internos em erros (`HTTP 500` retorna mensagem genérica para o cliente).

---

## O que a v1.0 ainda não faz

Para manter transparência técnica, estes recursos ficam para versões futuras:

- **Autenticação multiusuário (OAuth 2.1 / JWT):** ainda não há login individual nem isolamento de dados por `user_id` no banco.
- **Criptografia em repouso no SQLite:** o arquivo `inception.db` local não é criptografado por padrão; a proteção depende do sistema operacional.
- **Rate limiting e HTTPS nativo:** em exposição pública fora da rede local, recomenda-se rodar atrás de um proxy reverso (ex.: Railway, Render ou Nginx com TLS).

---

## Reportando uma vulnerabilidade

Se você encontrar uma falha de segurança no projeto, **não abra uma issue pública**. Utilize o recurso de **Private Vulnerability Reporting** na aba *Security* do repositório no GitHub para que possamos avaliar e corrigir o problema com segurança.