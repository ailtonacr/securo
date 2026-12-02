# RFC: avaliar substituição do Celery por um worker assíncrono

- Data: 2026-12-02
- Status: proposto; avaliação adiada por decisão do usuário. Nenhuma migração autorizada.
- Escopo: fork `ailtonacr/securo`, branch `feat/pluggy-user-credentials`.
- Referência: [ADR 0007 — Background work on Celery and Redis](adr/0007-background-work-on-celery.md), que continua vigente.
- Candidato prioritário para prova de conceito: [Procrastinate](https://github.com/procrastinate-org/procrastinate), com PostgreSQL como fila.

## Contexto e linha de base

A stack local usa FastAPI, PostgreSQL, Redis, Celery Worker (concurrency=2), Celery Beat, MCP e frontend. O objetivo é reduzir processos e memória em repouso, sem perder confiabilidade ou alterar a semântica financeira. Em 02/12/2026, `docker stats --no-stream` na stack `securo-validation`, ainda executando o commit `05ef548`, mostrou:

| Serviço | MiB |
|---|---:|
| Celery Worker | 322,00 |
| Celery Beat | 150,30 |
| FastAPI | 226,00 |
| MCP | 123,70 |
| PostgreSQL | 66,48 |
| Redis | 34,42 |
| Frontend | 15,01 |
| Total | 937,91 |

Celery Worker + Beat: 472,30 MiB (50,4% do total). Medição pontual, sem carga controlada; não é benchmark nem garantia de economia. O restante soma 465,61 MiB. Se o substituto usasse 120 MiB e todo o restante permanecesse igual, o total hipotético seria 585,61 MiB (redução de 352,30 MiB, ou 37,6%). Medir também o aumento de memória/IO do PostgreSQL.

## Alternativas

| Alternativa | Avaliação |
|---|---|
| Celery otimizado | Comparador obrigatório: concurrency=1, pool solo e/ou Beat integrado apenas em instalação de worker único; preservar configuração atual como baseline. |
| Procrastinate | Prioridade: fila persistente no PostgreSQL, execução asyncio, agendamento periódico integrado, retries e locks. Validar API, versão, compatibilidade Python/Postgres e recuperação de jobs interrompidos antes de adotar. |
| SAQ | Alternativa assíncrona com backends Redis/PostgreSQL; verificar suporte e semântica da versão escolhida. |
| Taskiq | Alternativa assíncrona; broker/scheduler e processos extras precisam ser avaliados. |
| APScheduler | Bom para agendamento; avaliar persistência, distribuição e necessidade de fila confiável de acordo com a versão. |
| Coolify Scheduled Tasks | Cron externo pode substituir rotinas periódicas simples, mas não cobre por si só a fila de jobs sob demanda, retentativas e recuperação de falhas. Não acoplar a lógica financeira ao deploy. |
| Worker próprio | Evitar: manutenção de locks, leases, retries, recuperação, observabilidade e concorrência seria nossa responsabilidade. |

Não introduzir RabbitMQ para este objetivo. Redis permanece inicialmente: `backend/app/core/rate_limit.py`, `backend/app/core/redis.py` e `backend/app/plugins/connections.py` têm usos além do Celery. Não remover rate limiting nem locks de plugins para economizar RAM.

## Inventário a preservar

Fonte: `backend/app/worker.py` e os módulos de tarefas registrados nele. São dez rotinas regulares e três condicionais:

| Rotina | Intervalo atual |
|---|---|
| Sincronizar bancos | 1h, respeitando intervalo mínimo por conexão e backoff |
| Gerar recorrências | 1h |
| Gerar faturas recorrentes | 1h |
| Aplicar crescimento de ativos | 1h |
| Atualizar preços de mercado | 24h |
| Sincronizar câmbio | 12h |
| Recarimbar câmbio de recorrências | 12h |
| Corrigir câmbio de fallback | 12h |
| Backups agendados | 1h |
| Avaliar notificações | 1h |
| Entregar notificações externas | 60s, se houver canal externo configurado |
| Sincronizar plugins | 5min, se habilitados |
| Automações de agentes | 60s, se habilitadas |

Preservar também extração de documentos, ingestão de conhecimento, sincronização e rotinas manuais de plugins (incluindo retry com countdown). Mapear todos os disparos `.delay`, `.apply_async`, `send_task` e demais interfaces na revisão futura, incluindo feature flags, política de timeout e resultados consumidos. Não presumir equivalência entre intervalos Celery e cron.

## Prova de conceito futura

1. Consolidar primeiro a auditoria pendente da branch atual, incluindo migração 151 e testes de integração; então criar uma branch experimental a partir de uma revisão estável. Manter produção, main e Coolify intactos.
2. Usar banco e dados sintéticos isolados, sem tokens bancários reais nem envio de e-mails. Fixar versões do candidato e documentar schema de jobs, dependências, upgrade/downgrade e rollback.
3. Adaptar a camada de tarefas sem duplicar a lógica dos serviços. Aproveitar coroutines existentes; não chamar `asyncio.run` dentro de um loop ativo. Gerenciar engine/pool, sessões por job/workspace, timezone, RLS e suspensão. Preservar limites e prioridades, com concorrência inicialmente pequena.
4. Reproduzir todos os agendamentos e disparos sob demanda, retries com backoff, deduplicação, proteção de execuções concorrentes e recuperação após queda. Validar comportamento de atraso/catch-up, DST, reinício do worker/Postgres, perda de conexão e encerramento gracioso. Preservar idempotência da importação bancária, recorrências, faturas, regras e backups. E-mails não devem ser reenviados automaticamente quando a entrega for incerta. Automações devem manter histórico, isolamento e permissões restritas de categorização; nenhuma ampliação de escrita da IA.
5. Comparar Celery atual, Celery otimizado e candidato em condições iguais: mesmas versões, dados, host, concorrência e workload. Medir RAM total da stack (repouso estabilizado e pico), CPU, latência da fila, duração dos jobs, throughput, conexões/IO do PostgreSQL e crescimento/retenção da tabela de jobs. Repetir as medições e registrar p50/p95 e falhas. Exercitar jobs simultâneos e reinícios.
6. Critério de aceitação: paridade funcional e de segurança, testes de regressão e PostgreSQL aprovados, nenhuma perda/duplicação indevida de dados, redução relevante de recursos confirmada empiricamente e operação/rollback simples. Se o ganho não justificar a manutenção do fork, manter Celery otimizado.
7. Se aprovado posteriormente, planejar migração com backup, drain das filas antigas, transferência ou reconciliação explícita de jobs pendentes, scheduler único durante o corte e rollback testado. Só então criar ADR que substitua o 0007 e atualizar os composes de dev/prod. Não executar ambos os agendadores contra o mesmo banco durante a transição.

## Estado

Nenhuma dependência, worker, scheduler, configuração de deploy ou banco foi alterado por esta proposta. O benchmark ainda não foi executado; a escolha definitiva depende dos resultados e da aprovação do usuário. As correções da auditoria anterior permanecem em andamento e não são parte deste RFC.
