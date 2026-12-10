"""Teste rápido do sistema inteiro: abre todas as páginas e confere os fluxos principais.

Como rodar (na pasta do projeto, com o ambiente virtual ativo):
    python -m unittest tests.test_sistema -v

Usa um banco temporário próprio; NÃO toca em instance/fmabc_eventos.db.
"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="fmabc_teste_")
# Anexos do teste vão para uma pasta temporária, nunca para instance/anexos.
os.environ["FMABC_ANEXOS_DIR"] = str(Path(_TMP) / "anexos")
# Nunca enviar e-mails reais durante o teste, mesmo que o .env tenha SMTP configurado.
os.environ["SMTP_HOST"] = ""
os.environ["SMTP_FROM"] = ""
os.environ["LEMBRETES_AUTOMATICOS"] = "0"
os.environ["DATABASE_PATH"] = str(Path(_TMP) / "teste.db")
os.environ["ADMIN_EMAIL"] = "admin@teste.br"
os.environ["ADMIN_PASSWORD"] = "senha-teste-123"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app as sistema  # noqa: E402


class SistemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sistema.app.config["PROPAGATE_EXCEPTIONS"] = False
        cls.client = sistema.app.test_client()
        cls.client.get("/login")
        cls._post(cls, "/login", {"email": "admin@teste.br", "password": "senha-teste-123"})
        publico = sistema.app.test_client()
        publico.get("/solicitar")
        dados = {
            "organizer_email": "solicitante@fmabc.br", "contact_email": "contato@fmabc.br", "start_date": "2099-05-10",
            "title": "Evento de teste", "start_time": "09h00", "end_time": "12h00", "department": "Teste",
            "organizer_name": "Pessoa Teste", "audience": "Alunos", "expected_attendees": "80", "description": "Teste",
            "organizer_phone": "11999999999", "authorized_by": "Reitoria", "cost_center": "000",
            "event_category": "Congresso / Simpósio", "event_modes": "Presencial", "support": "TI",
            "venues": "Salão Nobre - 81 lugares", "requested_items": "Coffee break",
        }
        cls._post(cls, "/solicitar", dados, publico)
        cls._post(cls, "/eventos/1/status", {"status": "aprovado", "priority": "Normal"})

    def _post(self, url, data, client=None):
        client = client or self.client
        with client.session_transaction() as s:
            token = s.get("_csrf")
        return client.post(url, data={**data, "_csrf": token})

    def test_todas_as_paginas_abrem(self):
        paginas = ["/", "/triagem", "/eventos", "/agenda", "/comunicacao", "/relatorios",
                   "/relatorios/comparativo-custos", "/relatorios/exportar.csv", "/checklist-consolidado",
                   "/checklist-prazos", "/modelos-checklist", "/cadastros-apoio", "/formulario-publico", "/equipe", "/manual?q=mesa",
                   "/eventos/1", "/eventos/1/editar", "/eventos/1/roteiro", "/eventos/1/orcamento",
                   "/eventos/1/ocorrencias", "/eventos/1/mensagens", "/eventos/1/horas", "/eventos/1/relatorio", "/eventos/1/finalizar", "/eventos/1/checklist/imprimir", "/espacos",
                   "/horas", "/horas/relatorio",
                   "/eventos/1/checklist", "/eventos/1/checklist?agrupar=etapa", "/eventos/1/checklist?agrupar=responsavel"]
        for url in paginas:
            with self.subTest(url=url):
                self.assertLess(self.client.get(url).status_code, 400, url)

    def test_orcamento_e_cotacao(self):
        self._post("/eventos/1/orcamento", {"action": "add", "item_name": "Coffee", "estimated_amount": "1.500",
                                            "contracted_amount": "1.400,00", "status": "previsto"})
        pagina = self.client.get("/eventos/1/orcamento").get_data(as_text=True)
        self.assertIn("1500,00", pagina)
        self.assertIn("1400,00", pagina)

    def test_leitura_de_valores_horarios_e_locais(self):
        self.assertEqual(sistema._parse_money("1.500"), 1500)
        self.assertEqual(sistema._parse_money("1.500,50"), 1500.5)
        self.assertEqual(sistema._time_values_to_minutes("7h às 17h"), [420, 1020])
        self.assertEqual(sistema._normalize_venue_key("Anfiteatro Dr. David Uip"),
                         sistema._normalize_venue_key("Auditório David Uip - 280 lugares"))

    def test_campo_personalizado(self):
        db = sistema.sqlite3.connect(os.environ["DATABASE_PATH"])
        template_id, task_id = db.execute("SELECT template_id, id FROM tasks WHERE event_id=1 AND template_id IS NOT NULL LIMIT 1").fetchone()
        self._post("/modelos-checklist", {"action": "add_field", "template_id": template_id,
                                          "field_label": "Pedido", "field_type": "text"})
        field_id = db.execute("SELECT id FROM task_template_fields WHERE template_id=?", (template_id,)).fetchone()[0]
        titulo = db.execute("SELECT title FROM tasks WHERE id=?", (task_id,)).fetchone()[0]
        self._post(f"/eventos/1/tarefas/{task_id}/editar", {"title": titulo, "status": "pendente", f"custom_field_{field_id}": "PC-1"})
        self.assertIn("PC-1", self.client.get("/eventos/1/checklist").get_data(as_text=True))

    def test_bloqueio_de_espaco_e_varios_dias(self):
        db = sistema.sqlite3.connect(os.environ["DATABASE_PATH"])
        venue_id = db.execute("SELECT id FROM venues WHERE name='Auditório David Uip'").fetchone()[0]
        self._post("/espacos", {"action": "add_block", "venue_id": venue_id, "block_start_date": "2099-06-01",
                                "block_end_date": "2099-06-02", "block_reason": "Manutenção"})
        publico = sistema.app.test_client()
        publico.get("/solicitar")
        resposta = publico.get("/api/agenda/verificar-reserva?start_date=2099-05-31&end_date=2099-06-01&start_time=09h00"
                               "&end_time=10h00&venues=Audit%C3%B3rio+David+Uip+-+280+lugares").get_json()
        self.assertTrue(resposta["conflict"])
        self.assertIn("Manutenção", resposta["message"])

    def test_comentario_e_anexo(self):
        import io
        self._post("/eventos/1/comentarios", {"comment": "Comentário de teste"})
        with self.client.session_transaction() as s:
            token = s.get("_csrf")
        self.client.post("/eventos/1/anexos", data={"_csrf": token, "category": "Outro",
                                                    "attachment": (io.BytesIO(b"conteudo"), "teste.txt")},
                         content_type="multipart/form-data")
        pagina = self.client.get("/eventos/1").get_data(as_text=True)
        self.assertIn("Comentário de teste", pagina)
        self.assertIn("teste.txt", pagina)

    def test_pedido_de_informacoes_e_caixa_de_saida(self):
        db = sistema.sqlite3.connect(os.environ["DATABASE_PATH"])
        self._post("/eventos/1/status", {"status": "aguardando_informacoes", "priority": "Normal",
                                         "notify_requester": "yes", "message_to_requester": "Envie o ofício."})
        token = db.execute("SELECT token FROM info_requests WHERE event_id=1 AND status='aberta'").fetchone()[0]
        publico = sistema.app.test_client()
        publico.get(f"/responder/{token}")
        with publico.session_transaction() as s:
            csrf = s.get("_csrf")
        publico.post(f"/responder/{token}", data={"_csrf": csrf, "answered_by": "Pessoa", "answer": "Segue."})
        self.assertEqual(db.execute("SELECT status FROM events WHERE id=1").fetchone()[0], "em_triagem")
        pagina = self.client.get("/emails").get_data(as_text=True)
        self.assertIn("Informações necessárias", pagina)

    def test_calendario_ics(self):
        self.client.get("/emails")
        db = sistema.sqlite3.connect(os.environ["DATABASE_PATH"])
        perto = (sistema.date.today() + sistema.timedelta(days=10)).isoformat()
        db.execute("UPDATE events SET start_date=?, end_date=? WHERE id=1", (perto, perto))
        db.commit()
        token = db.execute("SELECT ics_token FROM users WHERE email='admin@teste.br'").fetchone()[0]
        resposta = sistema.app.test_client().get(f"/agenda.ics?token={token}").get_data(as_text=True)
        self.assertIn("BEGIN:VCALENDAR", resposta)
        self.assertIn("Evento de teste", resposta)

    def test_checklist_um_clique_lote_e_observacao(self):
        db = sistema.sqlite3.connect(os.environ["DATABASE_PATH"])
        ids = [r[0] for r in db.execute("SELECT id FROM tasks WHERE event_id=1 ORDER BY id LIMIT 3").fetchall()]
        with self.client.session_transaction() as s:
            token = s.get("_csrf")
        r = self.client.post(f"/eventos/1/tarefas/{ids[0]}/alternar", data={"_csrf": token}, headers={"X-Requested-With": "fetch"})
        self.assertTrue(r.get_json()["task"]["done"])
        r = self.client.post(f"/eventos/1/tarefas/{ids[0]}/observacoes", data={"_csrf": token, "text": "Nota de teste"},
                             headers={"X-Requested-With": "fetch"})
        self.assertTrue(r.get_json()["ok"])
        self._post("/eventos/1/tarefas/lote", {"action": "atribuir", "task_ids": ids[1:], "assigned_to": "TI"})
        self.assertEqual({r[0] for r in db.execute(f"SELECT assigned_to FROM tasks WHERE id IN ({ids[1]},{ids[2]})")}, {"TI"})
        pagina = self.client.get("/eventos/1/checklist").get_data(as_text=True)
        self.assertIn("Nota de teste", pagina)

    def test_eventos_com_abas_e_triagem_antiga(self):
        pagina = self.client.get("/eventos?aba=todos").get_data(as_text=True)
        self.assertIn("Para triar", pagina)
        self.assertIn("Evento de teste", pagina)
        resposta = self.client.get("/triagem")
        self.assertEqual(resposta.status_code, 302)
        self.assertIn("aba=triar", resposta.headers["Location"])

    def test_acompanhamento_exige_protocolo_e_email(self):
        with sistema.app.app_context():
            protocolo = sistema.get_db().execute("SELECT protocol FROM events WHERE id=1").fetchone()[0]
        visitante = sistema.app.test_client()
        visitante.get("/acompanhar")
        # Só o protocolo (link de e-mail aberto em outro navegador): não mostra o evento.
        pagina = visitante.get(f"/acompanhar?protocol={protocolo}").get_data(as_text=True)
        self.assertNotIn("Evento de teste", pagina)
        # E-mail errado: não mostra.
        pagina = self._post("/acompanhar", {"protocol": protocolo, "email": "outra@pessoa.br"}, visitante).get_data(as_text=True)
        self.assertNotIn("Evento de teste", pagina)
        # Mensagem sem confirmar: recusada.
        self._post("/acompanhar/mensagem", {"protocol": protocolo, "message": "Mensagem sem confirmar"}, visitante)
        # E-mail de contato (sem diferenciar maiúsculas) libera a consulta.
        pagina = self._post("/acompanhar", {"protocol": protocolo, "email": " Contato@FMABC.br "}, visitante).get_data(as_text=True)
        self.assertIn("Evento de teste", pagina)
        # Depois de confirmado, o link só com protocolo e o envio de mensagem funcionam.
        self.assertIn("Evento de teste", visitante.get(f"/acompanhar?protocol={protocolo}").get_data(as_text=True))
        self._post("/acompanhar/mensagem", {"protocol": protocolo, "message": "Mensagem confirmada"}, visitante)
        with sistema.app.app_context():
            corpos = {r[0] for r in sistema.get_db().execute("SELECT body FROM event_messages WHERE event_id=1")}
        self.assertIn("Mensagem confirmada", corpos)
        self.assertNotIn("Mensagem sem confirmar", corpos)

    def test_calendario_de_eventos_e_calendario_geral(self):
        with sistema.app.app_context():
            data = sistema.get_db().execute("SELECT start_date FROM events WHERE id=1").fetchone()[0]
        ano, mes = int(data[:4]), int(data[5:7])
        de_eventos = lambda: self.client.get(f"/agenda?year={ano}&month={mes}").get_data(as_text=True)
        geral = lambda: self.client.get(f"/agenda/geral?year={ano}&month={mes}").get_data(as_text=True)
        # Padrão: aparece nos dois calendários.
        self.assertIn("Evento de teste", de_eventos())
        self.assertIn("Evento de teste", geral())
        detalhe = self.client.get("/eventos/1").get_data(as_text=True)
        self.assertIn("Em qual calendário este item aparece?", detalhe)
        # Marcado como geral: sai do calendário de eventos e continua no geral.
        self._post("/eventos/1/calendario", {"calendar_scope": "geral"})
        self.assertNotIn("Evento de teste", de_eventos())
        self.assertIn("Evento de teste", geral())
        with sistema.app.app_context():
            registro = sistema.get_db().execute(
                "SELECT summary FROM event_change_log WHERE event_id=1 AND kind='calendario' ORDER BY id DESC"
            ).fetchone()
        self.assertIn("Calendário geral", registro[0])
        # Na visão geral, o item do calendário geral tem nome e cor próprios.
        painel = self.client.get("/").get_data(as_text=True)
        self.assertIn("featured-event-general", painel)
        self.assertIn("CALENDÁRIO GERAL", painel)
        self.assertNotIn("EVENTO 1", painel)
        # Valor inválido é recusado.
        self.assertEqual(self._post("/eventos/1/calendario", {"calendar_scope": "outro"}).status_code, 400)
        # Volta para o calendário de eventos.
        self._post("/eventos/1/calendario", {"calendar_scope": "eventos"})
        self.assertIn("Evento de teste", de_eventos())
        painel = self.client.get("/").get_data(as_text=True)
        self.assertIn("EVENTO 1", painel)
        self.assertNotIn("featured-event-general", painel)

    def test_atividade_geral_direto_no_calendario_geral(self):
        self.assertEqual(self.client.get("/agenda/geral/atividades/nova").status_code, 200)
        # Validação: término antes do início é recusado e nada é gravado.
        self._post("/agenda/geral/atividades/nova", {"title": "Atividade inválida", "start_date": "2099-07-10",
                                                      "start_time": "10h00", "end_time": "09h00"})
        self._post("/agenda/geral/atividades/nova", {"title": "Vestibular 2100", "start_date": "2099-07-10",
                                                      "end_date": "2099-07-11", "start_time": "08h00", "end_time": "12h00",
                                                      "location": "Salão Nobre", "responsible": "Secretaria"})
        with sistema.app.app_context():
            linhas = sistema.get_db().execute("SELECT id, title, end_date FROM general_activities").fetchall()
        self.assertEqual([r["title"] for r in linhas], ["Vestibular 2100"])
        atividade_id = linhas[0]["id"]
        self.assertEqual(linhas[0]["end_date"], "2099-07-11")
        # Aparece no calendário geral, nos dois dias, e não no calendário de eventos.
        geral = self.client.get("/agenda/geral?year=2099&month=7").get_data(as_text=True)
        self.assertEqual(geral.count(f'href="/agenda/geral/atividades/{atividade_id}"'), 2)
        self.assertNotIn("Vestibular 2100", self.client.get("/agenda?year=2099&month=7").get_data(as_text=True))
        # Não entra na lista de eventos.
        self.assertNotIn("Vestibular 2100", self.client.get("/eventos?aba=todos").get_data(as_text=True))
        # Aparece na visão geral, depois do evento (que é antes), como item do calendário geral.
        painel = self.client.get("/").get_data(as_text=True)
        self.assertIn("Vestibular 2100", painel)
        self.assertIn(f'href="/agenda/geral/atividades/{atividade_id}"', painel)
        self.assertLess(painel.index("Evento de teste"), painel.index("Vestibular 2100"))
        self.assertIn("Atividade geral", painel)
        # Edição e remoção.
        self.assertIn("Vestibular 2100", self.client.get(f"/agenda/geral/atividades/{atividade_id}").get_data(as_text=True))
        self._post(f"/agenda/geral/atividades/{atividade_id}", {"title": "Vestibular 2100 — 2ª fase", "start_date": "2099-07-10"})
        self.assertIn("2ª fase", self.client.get("/agenda/geral?year=2099&month=7").get_data(as_text=True))
        self._post(f"/agenda/geral/atividades/{atividade_id}", {"action": "delete"})
        self.assertNotIn("Vestibular 2100", self.client.get("/agenda/geral?year=2099&month=7").get_data(as_text=True))
        self.assertEqual(self.client.get(f"/agenda/geral/atividades/{atividade_id}").status_code, 404)

    def test_nome_da_pessoa_no_cadastro_de_acesso(self):
        # Sem nome: recusado.
        self._post("/equipe", {"action": "create", "full_name": "  ", "email": "sem.nome@fmabc.br",
                               "password": "senha123", "role": "staff"})
        # Com nome: criado, espaços extras removidos.
        self._post("/equipe", {"action": "create", "full_name": "  Maria   da Silva ", "email": "maria.silva@fmabc.br",
                               "password": "senha123", "role": "staff"})
        with sistema.app.app_context():
            db = sistema.get_db()
            self.assertIsNone(db.execute("SELECT id FROM users WHERE email='sem.nome@fmabc.br'").fetchone())
            maria = db.execute("SELECT id, full_name FROM users WHERE email='maria.silva@fmabc.br'").fetchone()
        self.assertEqual(maria["full_name"], "Maria da Silva")
        pagina = self.client.get("/equipe").get_data(as_text=True)
        self.assertIn("Maria da Silva", pagina)
        self.assertIn("Nome completo", pagina)
        # O nome aparece na lista de responsáveis da triagem.
        self.assertIn("Maria da Silva (maria.silva@fmabc.br)", self.client.get("/eventos/1").get_data(as_text=True))
        # Edição do nome.
        self._post("/equipe", {"action": "update", "user_id": str(maria["id"]), "full_name": "Maria Souza",
                               "email": "maria.silva@fmabc.br", "role": "staff"})
        self.assertIn("Maria Souza", self.client.get("/equipe").get_data(as_text=True))
        # Ao entrar, o nome aparece no menu lateral.
        pessoa = sistema.app.test_client()
        pessoa.get("/login")
        self._post("/login", {"email": "maria.silva@fmabc.br", "password": "senha123"}, pessoa)
        self._post("/trocar-senha", {"current_password": "senha123", "new_password": "minha-senha-1",
                                     "confirm_password": "minha-senha-1"}, pessoa)
        self.assertIn("Maria Souza", pessoa.get("/eventos").get_data(as_text=True))

    def test_inclusao_em_lote_com_troca_de_senha_no_primeiro_acesso(self):
        lista = ("Ana Paula; ana.paula@fmabc.br\n"
                 "bruno.reis@fmabc.br\tBruno Reis\n"      # colado de planilha, ordem invertida
                 "Sem Email\n"
                 "Ana Paula; ANA.PAULA@fmabc.br\n"         # repetido
                 "admin@teste.br; Admin\n")                # já tem acesso
        self._post("/equipe", {"action": "bulk_create", "people": lista, "default_password": "padrao2026",
                               "role": "staff"})
        pagina = self.client.get("/equipe").get_data(as_text=True)
        self.assertIn("2 acesso(s) criado(s)", pagina)
        self.assertIn("e-mail repetido", pagina)
        self.assertIn("já tinha acesso", pagina)
        self.assertIn("Aguardando primeiro acesso", pagina)
        with sistema.app.app_context():
            db = sistema.get_db()
            bruno = db.execute("SELECT full_name, role, must_change_password FROM users WHERE email='bruno.reis@fmabc.br'").fetchone()
        self.assertEqual((bruno["full_name"], bruno["role"], bruno["must_change_password"]), ("Bruno Reis", "staff", 1))

        pessoa = sistema.app.test_client()
        pessoa.get("/login")
        resposta = self._post("/login", {"email": "bruno.reis@fmabc.br", "password": "padrao2026"}, pessoa)
        self.assertTrue(resposta.headers["Location"].endswith("/trocar-senha"))
        # Nenhuma outra página abre antes da troca.
        for caminho in ("/eventos", "/agenda", "/painel"):
            r = pessoa.get(caminho)
            if r.status_code == 302:
                self.assertTrue(r.headers["Location"].endswith("/trocar-senha"), caminho)
        # Recusas: senha atual errada, curta, igual à padrão, confirmação diferente.
        for dados in ({"current_password": "errada", "new_password": "nova-senha-1", "confirm_password": "nova-senha-1"},
                      {"current_password": "padrao2026", "new_password": "curta", "confirm_password": "curta"},
                      {"current_password": "padrao2026", "new_password": "padrao2026", "confirm_password": "padrao2026"},
                      {"current_password": "padrao2026", "new_password": "nova-senha-1", "confirm_password": "outra-senha"}):
            self._post("/trocar-senha", dados, pessoa)
            self.assertEqual(pessoa.get("/eventos").status_code, 302)
        sistema._ATTEMPTS.clear()
        self._post("/trocar-senha", {"current_password": "padrao2026", "new_password": "nova-senha-1",
                                     "confirm_password": "nova-senha-1"}, pessoa)
        self.assertEqual(pessoa.get("/eventos").status_code, 200)
        # A senha padrão deixou de funcionar; a nova funciona.
        outro = sistema.app.test_client(); outro.get("/login")
        self.assertEqual(self._post("/login", {"email": "bruno.reis@fmabc.br", "password": "padrao2026"}, outro).status_code, 200)
        r = self._post("/login", {"email": "bruno.reis@fmabc.br", "password": "nova-senha-1"}, outro)
        self.assertFalse(r.headers["Location"].endswith("/trocar-senha"))
        # Redefinição pelo administrador volta a exigir a troca.
        with sistema.app.app_context():
            bruno_id = sistema.get_db().execute("SELECT id FROM users WHERE email='bruno.reis@fmabc.br'").fetchone()["id"]
        self._post("/equipe", {"action": "change_password", "user_id": str(bruno_id),
                               "new_password": "redefinida1", "confirm_password": "redefinida1"})
        self.assertTrue(outro.get("/eventos").headers["Location"].endswith("/trocar-senha"))
        sistema._ATTEMPTS.clear()

    def test_chat_do_manual_limita_perguntas_quando_ia_ligada(self):
        visitante = sistema.app.test_client()
        visitante.get("/manual")
        original_key, original_ask = sistema.anthropic_api_key, sistema.ask_manual_assistant
        publico = sys.modules["sistema.publico"]
        try:
            publico.anthropic_api_key = lambda: "chave-falsa"
            publico.ask_manual_assistant = lambda *a, **k: "resposta"
            codigos = [self._post("/manual/chat", {"question": "mesa"}, visitante).status_code
                       for _ in range(publico.MANUAL_CHAT_LIMIT_PER_IP + 1)]
        finally:
            publico.anthropic_api_key, publico.ask_manual_assistant = original_key, original_ask
            sistema._ATTEMPTS.clear()
        self.assertEqual(codigos[:-1], [200] * publico.MANUAL_CHAT_LIMIT_PER_IP)
        self.assertEqual(codigos[-1], 429)


if __name__ == "__main__":
    unittest.main(verbosity=2)
