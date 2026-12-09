"""Administração: cadastros de apoio, equipe e acessos, espaços e bloqueios."""
from __future__ import annotations

from .core import *  # noqa: F401,F403


def _forget_venue_cache() -> None:
    for key in ("_venue_rows_active", "_venue_rows_all", "_venue_alias_map", "_venue_unmanaged"):
        g.pop(key, None)


@app.route("/cadastros-apoio", methods=["GET", "POST"])
@login_required
def support_catalog_management():
    if session.get("user_role") != "admin":
        abort(404)
    db = get_db()
    categories = ["Materiais", "Infraestrutura", "Comunicação", "Credenciamento", "Logística", "Fornecedores", "Outro"]
    if request.method == "POST":
        action = request.form.get("action", "create")
        if action == "toggle":
            catalog_id = request.form.get("catalog_id", type=int)
            row = db.execute("SELECT * FROM support_catalog WHERE id = ?", (catalog_id,)).fetchone()
            if row:
                db.execute("UPDATE support_catalog SET active = ?, updated_at = ? WHERE id = ?", (0 if row["active"] else 1, now_iso(), catalog_id))
                db.commit()
                flash("Cadastro ativado/inativado.", "success")
            return redirect(url_for("support_catalog_management"))
        name = request.form.get("name", "").strip()
        status = request.form.get("status", "Precisa confirmar")
        try:
            quantity = int(request.form.get("quantity")) if (request.form.get("quantity") or "").strip() else None
            if quantity is not None and quantity < 0:
                raise ValueError
        except ValueError:
            quantity = -1
        if not name:
            flash("Informe o nome do item ou recurso.", "error")
        elif status not in SUPPORT_CATALOG_STATUSES:
            flash("Status do cadastro inválido.", "error")
        elif quantity == -1:
            flash("A quantidade deve ser um número igual ou maior que zero.", "error")
        else:
            values = (name[:180], request.form.get("category", "Outro")[:80], quantity,
                      request.form.get("location", "").strip()[:240] or None, status,
                      request.form.get("notes", "").strip()[:2000] or None)
            if action == "update":
                catalog_id = request.form.get("catalog_id", type=int)
                db.execute("""UPDATE support_catalog SET name=?, category=?, quantity=?, location=?, status=?, notes=?, updated_at=? WHERE id=?""",
                           (*values, now_iso(), catalog_id))
                flash("Cadastro atualizado.", "success")
            else:
                db.execute("""INSERT INTO support_catalog(name, category, quantity, location, status, notes, active, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, 1, ?)""", (*values, now_iso()))
                flash("Item adicionado ao cadastro de apoio.", "success")
            db.commit()
            return redirect(url_for("support_catalog_management"))
    records = db.execute("SELECT * FROM support_catalog ORDER BY active DESC, category, name").fetchall()
    return render_template("support_catalog.html", records=records, categories=categories)


@app.route("/formulario-publico", methods=["GET", "POST"])
@login_required
def public_form_fields_management():
    """Perguntas personalizadas adicionadas ao formulário público de solicitação de eventos.
    Escopo intencionalmente limitado a criar/ativar/inativar/remover/reordenar novas perguntas:
    as perguntas originais (01 a 17) são fixas no formulário e não podem ser editadas aqui."""
    if session.get("user_role") != "admin":
        abort(404)
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "create")
        field_id = request.form.get("field_id", type=int)
        field = db.execute("SELECT * FROM custom_form_fields WHERE id=?", (field_id,)).fetchone() if field_id else None
        if action in {"toggle", "delete", "move_up", "move_down"} and not field:
            flash("Pergunta personalizada não encontrada.", "error")
            return redirect(url_for("public_form_fields_management"))

        if action == "toggle":
            db.execute("UPDATE custom_form_fields SET active=?, updated_at=? WHERE id=?",
                       (0 if field["active"] else 1, now_iso(), field_id))
            db.commit()
            flash("Pergunta ativada." if not field["active"] else "Pergunta inativada: ela deixa de aparecer no formulário, mas as respostas já recebidas são mantidas.", "success")
            return redirect(url_for("public_form_fields_management"))

        if action == "delete":
            db.execute("DELETE FROM custom_form_fields WHERE id=?", (field_id,))
            db.commit()
            flash("Pergunta removida do formulário. As respostas já recebidas continuam no histórico de cada evento.", "success")
            return redirect(url_for("public_form_fields_management"))

        if action in {"move_up", "move_down"}:
            siblings = db.execute("SELECT id, sort_order FROM custom_form_fields ORDER BY sort_order, id").fetchall()
            ids = [s["id"] for s in siblings]
            pos = ids.index(field_id)
            swap_pos = pos - 1 if action == "move_up" else pos + 1
            if 0 <= swap_pos < len(ids):
                other = siblings[swap_pos]
                db.execute("UPDATE custom_form_fields SET sort_order=? WHERE id=?", (other["sort_order"], field_id))
                db.execute("UPDATE custom_form_fields SET sort_order=? WHERE id=?", (field["sort_order"], other["id"]))
                db.commit()
            return redirect(url_for("public_form_fields_management"))

        label = (request.form.get("label") or "").strip()
        field_type = request.form.get("field_type", "text")
        options = _split_field_options(request.form.get("options"))
        required = 1 if request.form.get("required") else 0
        if not label:
            flash("Informe o texto da pergunta.", "error")
        elif field_type not in TASK_FIELD_TYPES:
            flash("Tipo de resposta inválido.", "error")
        elif field_type == "select" and len(options) < 2:
            flash("Informe pelo menos duas opções para uma pergunta de lista.", "error")
        else:
            order = db.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM custom_form_fields").fetchone()[0]
            db.execute("""INSERT INTO custom_form_fields(label, field_type, options, required, active, sort_order, created_at, updated_at)
                       VALUES (?, ?, ?, ?, 1, ?, ?, ?)""",
                       (label[:200], field_type, "\n".join(options) if field_type == "select" else None,
                        required, order, now_iso(), now_iso()))
            db.commit()
            flash("Pergunta adicionada. Ela já aparece no formulário de solicitação.", "success")
        return redirect(url_for("public_form_fields_management"))

    fields = _active_custom_form_fields(db, active_only=False)
    return render_template("public_form_fields.html", fields=fields, field_types=TASK_FIELD_TYPES)


@app.route("/espacos", methods=["GET", "POST"])
@login_required
def venue_management():
    """Cadastro de espaços: capacidade, recursos, apelidos e bloqueios de agenda."""
    if session.get("user_role") != "admin":
        abort(404)
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "create")
        venue_id = request.form.get("venue_id", type=int)
        venue = db.execute("SELECT * FROM venues WHERE id=?", (venue_id,)).fetchone() if venue_id else None
        anchor = f"#venue-{venue_id}" if venue_id else ""
        if action in {"update", "toggle", "add_block", "delete_block"} and not venue:
            flash("Espaço não encontrado.", "error")
            return redirect(url_for("venue_management"))

        if action == "toggle":
            db.execute("UPDATE venues SET active=?, updated_at=? WHERE id=?", (0 if venue["active"] else 1, now_iso(), venue_id))
            db.commit()
            flash("Espaço ativado." if not venue["active"] else "Espaço inativado: ele deixa de aparecer nos formulários, mas os eventos antigos são mantidos.", "success")
            return redirect(url_for("venue_management") + anchor)

        if action == "delete_block":
            db.execute("DELETE FROM venue_blocks WHERE id=? AND venue_id=?", (request.form.get("block_id", type=int), venue_id))
            db.commit()
            flash("Bloqueio removido.", "success")
            return redirect(url_for("venue_management") + anchor)

        if action == "add_block":
            start = normalize_date(request.form.get("block_start_date"))
            end = normalize_date(request.form.get("block_end_date") or request.form.get("block_start_date"))
            start_time = (request.form.get("block_start_time") or "").strip() or None
            end_time = (request.form.get("block_end_time") or "").strip() or None
            reason = (request.form.get("block_reason") or "").strip()[:240]
            if not start or not end or end < start:
                flash("Informe datas válidas para o bloqueio (o término não pode ser antes do início).", "error")
            elif not reason:
                flash("Informe o motivo do bloqueio (ex.: manutenção do ar-condicionado).", "error")
            elif (start_time or end_time) and not (start_time in TIME_OPTION_VALUES and end_time in TIME_OPTION_VALUES and _time_to_minutes(end_time) > _time_to_minutes(start_time)):
                flash("Para bloquear só parte do dia, informe início e término válidos; deixe ambos vazios para bloquear o dia inteiro.", "error")
            else:
                db.execute("""INSERT INTO venue_blocks(venue_id,start_date,end_date,start_time,end_time,reason,created_by,created_at)
                              VALUES (?,?,?,?,?,?,?,?)""", (venue_id, start, end, start_time, end_time, reason, session.get("user_email"), now_iso()))
                db.commit()
                in_period = db.execute("""SELECT * FROM events WHERE status<>'cancelado'
                                          AND start_date<=? AND COALESCE(NULLIF(end_date,''),start_date)>=? ORDER BY start_date""", (end, start)).fetchall()
                key = _normalize_venue_key(venue["name"])
                affected = [e for e in in_period if key in _event_venue_keys(e)]
                flash("Bloqueio registrado. Novas solicitações nesse período serão recusadas para este espaço.", "success")
                if affected:
                    flash(f"Atenção: {len(affected)} evento(s) já cadastrado(s) usam este espaço no período bloqueado: " + "; ".join(f"{e['title']} ({e['start_date'][8:10]}/{e['start_date'][5:7]})" for e in affected[:5]), "warning")
            return redirect(url_for("venue_management") + anchor)

        name = (request.form.get("name") or "").strip()[:160]
        try:
            capacity = int(request.form.get("capacity")) if (request.form.get("capacity") or "").strip() else None
            if capacity is not None and capacity < 0:
                raise ValueError
        except ValueError:
            flash("A capacidade deve ser um número inteiro.", "error")
            return redirect(url_for("venue_management") + anchor)
        if not name:
            flash("Informe o nome do espaço.", "error")
            return redirect(url_for("venue_management") + anchor)
        aliases = "\n".join(_split_field_options(request.form.get("aliases")))
        fields = (name, capacity, (request.form.get("building") or "").strip()[:160] or None,
                  (request.form.get("resources") or "").strip()[:1500] or None,
                  (request.form.get("accessibility") or "").strip()[:500] or None,
                  1 if request.form.get("managed") else 0, (request.form.get("notes") or "").strip()[:1500] or None)
        try:
            if action == "update":
                if venue["name"].strip().casefold() != name.casefold():
                    # Mantém o nome antigo como apelido para os eventos já registrados continuarem reconhecidos.
                    old_labels = [venue["name"], venue_label(venue)]
                    aliases = "\n".join(dict.fromkeys([a for a in aliases.split("\n") if a] + old_labels))
                db.execute("""UPDATE venues SET name=?, capacity=?, building=?, resources=?, accessibility=?, managed=?, notes=?,
                              aliases=?, updated_at=? WHERE id=?""", (*fields, aliases or None, now_iso(), venue_id))
                flash("Espaço atualizado.", "success")
            else:
                order = db.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM venues").fetchone()[0]
                db.execute("""INSERT INTO venues(name, capacity, building, resources, accessibility, managed, notes, aliases,
                              active, sort_order, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,1,?,?,?)""",
                           (*fields, aliases or None, order, now_iso(), now_iso()))
                flash("Espaço cadastrado. Ele já aparece no formulário de solicitação.", "success")
            db.commit()
        except sqlite3.IntegrityError:
            flash("Já existe um espaço com esse nome.", "error")
        _forget_venue_cache()
        return redirect(url_for("venue_management") + anchor)

    _forget_venue_cache()
    venues = _venue_rows(active_only=False)
    today = date.today().isoformat()
    blocks_by_venue = {}
    for block in db.execute("SELECT * FROM venue_blocks WHERE end_date>=? ORDER BY start_date, start_time", (today,)).fetchall():
        blocks_by_venue.setdefault(block["venue_id"], []).append(block)
    upcoming_by_key = {}
    horizon = (date.today() + timedelta(days=90)).isoformat()
    for event in db.execute("""SELECT * FROM events WHERE status NOT IN ('cancelado','encerrado','realizado')
                               AND COALESCE(NULLIF(end_date,''),start_date)>=? AND start_date<=? ORDER BY start_date, start_time""",
                            (today, horizon)).fetchall():
        for key in _event_venue_keys(event):
            upcoming_by_key.setdefault(key, []).append(event)
    unmatched = {}
    known_keys = {_normalize_venue_key(v["name"]) for v in venues}
    for event in db.execute("SELECT * FROM events WHERE status<>'cancelado'").fetchall():
        for key in _event_venue_keys(event):
            if key not in known_keys:
                unmatched.setdefault(_venue_label_for_key(event, key), 0)
                unmatched[_venue_label_for_key(event, key)] += 1
    return render_template("venues.html", venues=venues, blocks_by_venue=blocks_by_venue,
                           upcoming_by_venue={v["id"]: upcoming_by_key.get(_normalize_venue_key(v["name"]), []) for v in venues},
                           unmatched=sorted(unmatched.items(), key=lambda x: -x[1]))


@app.route("/equipe", methods=["GET", "POST"])
@login_required
def team_management():
    if session.get("user_role") != "admin":
        abort(404)
    db = get_db()
    if request.method == "POST":
        action = (request.form.get("action") or "create").strip()
        target_id = request.form.get("user_id", type=int)
        target = db.execute("SELECT * FROM users WHERE id = ?", (target_id,)).fetchone() if target_id else None

        if action == "create":
            full_name = " ".join((request.form.get("full_name") or "").split())[:120]
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            role = request.form.get("role", "staff")
            if not full_name:
                flash("Informe o nome da pessoa.", "error")
            elif "@" not in email or "." not in email.split("@")[-1]:
                flash("Informe um e-mail válido.", "error")
            elif len(password) < 6:
                flash("A senha deve ter pelo menos 6 caracteres.", "error")
            elif role not in {"staff", "admin"}:
                flash("Perfil de acesso inválido.", "error")
            else:
                try:
                    db.execute("INSERT INTO users(full_name, email, password_hash, role, is_active, must_change_password, created_at) VALUES (?, ?, ?, ?, 1, 1, ?)",
                               (full_name, email, generate_password_hash(password), role, now_iso()))
                    db.commit()
                    flash("Acesso criado. No primeiro login, a pessoa vai criar a própria senha.", "success")
                    return redirect(url_for("team_management"))
                except sqlite3.IntegrityError:
                    flash("Já existe um usuário cadastrado com esse e-mail.", "error")

        elif action == "update":
            if not target:
                flash("Usuário não encontrado.", "error")
            else:
                full_name = " ".join((request.form.get("full_name") or "").split())[:120]
                email = (request.form.get("email") or "").strip().lower()
                role = request.form.get("role", "staff")
                if not full_name:
                    flash("Informe o nome da pessoa.", "error")
                elif "@" not in email or "." not in email.split("@")[-1]:
                    flash("Informe um e-mail válido.", "error")
                elif role not in {"staff", "admin"}:
                    flash("Perfil de acesso inválido.", "error")
                elif target["id"] == session.get("user_id") and role != "admin":
                    flash("Você não pode remover seu próprio perfil de administrador. Outro administrador deve realizar essa alteração.", "error")
                elif target["role"] == "admin" and target["is_active"] and role != "admin" and db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1").fetchone()[0] <= 1:
                    flash("Não é possível retirar o perfil do último administrador ativo.", "error")
                else:
                    try:
                        db.execute("UPDATE users SET full_name=?, email=?, role=? WHERE id=?", (full_name, email, role, target_id))
                        db.commit()
                        if target_id == session.get("user_id"):
                            session["user_email"] = email
                            session["user_role"] = role
                            session["user_name"] = full_name
                        flash("Cadastro do usuário atualizado.", "success")
                    except sqlite3.IntegrityError:
                        flash("Já existe outro usuário com esse e-mail.", "error")

        elif action == "change_password":
            password = request.form.get("new_password", "")
            confirmation = request.form.get("confirm_password", "")
            if not target:
                flash("Usuário não encontrado.", "error")
            elif len(password) < 6:
                flash("A senha deve ter pelo menos 6 caracteres.", "error")
            elif password != confirmation:
                flash("A confirmação da senha não corresponde.", "error")
            else:
                # Senha definida por outra pessoa: o dono da conta troca no próximo acesso.
                must_change = 0 if target_id == session.get("user_id") else 1
                db.execute("UPDATE users SET password_hash=?, must_change_password=? WHERE id=?",
                           (generate_password_hash(password), must_change, target_id))
                db.commit()
                flash("Senha redefinida. No próximo acesso, a pessoa vai criar a própria senha." if must_change
                      else "Sua senha foi alterada.", "success")

        elif action == "bulk_create":
            password = request.form.get("default_password", "")
            role = request.form.get("role", "staff")
            entries, problems = _parse_bulk_users(request.form.get("people", ""))
            if len(password) < 6:
                flash("A senha padrão deve ter pelo menos 6 caracteres.", "error")
            elif role not in {"staff", "admin"}:
                flash("Perfil de acesso inválido.", "error")
            elif not entries and not problems:
                flash("Cole pelo menos uma linha com nome e e-mail.", "error")
            else:
                existing = {row["email"].lower() for row in db.execute("SELECT email FROM users").fetchall()}
                password_hash = generate_password_hash(password)
                created, skipped = [], []
                for full_name, email in entries:
                    if email in existing:
                        skipped.append(f"{email} — já tinha acesso")
                        continue
                    db.execute("INSERT INTO users(full_name, email, password_hash, role, is_active, must_change_password, created_at) VALUES (?, ?, ?, ?, 1, 1, ?)",
                               (full_name, email, password_hash, role, now_iso()))
                    existing.add(email)
                    created.append(email)
                db.commit()
                session["team_bulk_result"] = {"created": created, "skipped": skipped + problems}
                flash(f"{len(created)} acesso(s) criado(s) com a senha padrão. No primeiro login, cada pessoa vai criar a própria senha.",
                      "success" if created else "error")

        elif action == "toggle_active":
            if not target:
                flash("Usuário não encontrado.", "error")
            elif target_id == session.get("user_id"):
                flash("Você não pode bloquear sua própria conta enquanto está usando o sistema.", "error")
            elif target["role"] == "admin" and target["is_active"] and db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1").fetchone()[0] <= 1:
                flash("Não é possível bloquear o último administrador ativo.", "error")
            else:
                new_value = 0 if target["is_active"] else 1
                db.execute("UPDATE users SET is_active=? WHERE id=?", (new_value, target_id))
                db.commit()
                flash("Conta bloqueada." if not new_value else "Conta desbloqueada.", "success")

        elif action == "delete":
            if not target:
                flash("Usuário não encontrado.", "error")
            elif target_id == session.get("user_id"):
                flash("Você não pode excluir sua própria conta enquanto está usando o sistema.", "error")
            elif target["role"] == "admin" and target["is_active"] and db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1").fetchone()[0] <= 1:
                flash("Não é possível excluir o último administrador ativo.", "error")
            else:
                db.execute("DELETE FROM users WHERE id=?", (target_id,))
                db.commit()
                flash("Conta excluída.", "success")
        else:
            flash("Ação de administração não reconhecida.", "error")
        return redirect(url_for("team_management"))

    users = db.execute("SELECT id, full_name, email, role, is_active, must_change_password, created_at FROM users ORDER BY is_active DESC, created_at, email").fetchall()
    active_admins = db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1").fetchone()[0]
    bulk_result = session.pop("team_bulk_result", None)
    return render_template("team.html", users=users, active_admins=active_admins, bulk_result=bulk_result)


BULK_USERS_LIMIT = 300


def _parse_bulk_users(text: str):
    """Lê linhas "Nome; e-mail" (também aceita vírgula ou tabulação, em qualquer ordem,
    como vem de uma planilha). Devolve (pessoas válidas, linhas com problema)."""
    entries, problems, seen = [], [], set()
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if len(lines) > BULK_USERS_LIMIT:
        problems.append(f"Só as primeiras {BULK_USERS_LIMIT} linhas foram lidas; envie o restante em outra vez.")
        lines = lines[:BULK_USERS_LIMIT]
    for number, line in enumerate(lines, start=1):
        parts = [p.strip() for p in re.split(r"[;\t,]", line) if p.strip()]
        emails = [p for p in parts if "@" in p]
        names = [p for p in parts if "@" not in p]
        email = emails[0].lower() if len(emails) == 1 else ""
        full_name = " ".join(" ".join(names).split())[:120]
        if not email or "." not in email.split("@")[-1] or " " in email:
            problems.append(f"Linha {number} ({line[:60]}) — e-mail não encontrado ou inválido")
        elif not full_name:
            problems.append(f"Linha {number} ({email}) — falta o nome")
        elif email in seen:
            problems.append(f"Linha {number} ({email}) — e-mail repetido na lista")
        else:
            seen.add(email)
            entries.append((full_name, email))
    return entries, problems


# Ordem de dependência (tabela referenciada antes de quem a referencia), a mesma
# ordem em que o SCHEMA do sistema cria as tabelas — usada para a exportação
# completa do banco (migração para outro servidor/banco).
_FULL_DUMP_TABLES = [
    "users", "events", "tasks", "task_templates", "support_catalog", "departments",
    "event_department_updates", "department_task_history", "communication_batches",
    "communication_batch_events", "event_closures", "event_evaluations",
    "event_program_items", "event_budget_items", "event_incidents",
    "task_template_fields", "task_field_values", "custom_form_fields",
    "event_custom_field_values", "event_budget_quotes", "event_change_log",
    "event_messages", "venues", "venue_blocks", "event_attachments", "employees",
    "work_entries", "time_off_entries", "event_collaborators", "email_outbox",
    "info_requests", "reminder_log", "app_settings", "task_notes", "general_activities",
]


def _sql_literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "'\\x" + bytes(value).hex() + "'::bytea"
    text = str(value).replace("'", "''")
    return f"'{text}'"


@app.get("/admin/exportar-banco-completo")
@login_required
def export_full_database_dump():
    # Gera uma cópia completa dos dados de todas as tabelas em SQL (formato
    # PostgreSQL), para restaurar em outro servidor/banco na hora de migrar.
    # Não exporta a estrutura (CREATE TABLE) porque o próprio sistema já cria
    # as tabelas automaticamente na primeira vez que roda contra um banco vazio.
    if session.get("user_role") != "admin":
        abort(404)
    db = get_db()
    lines = [
        "-- Cópia completa dos dados do Sistema de Eventos FMABC",
        f"-- Gerada em {now_iso()}",
        "-- Como usar: rode o sistema uma vez contra o banco novo (vazio) para ele criar",
        "-- as tabelas sozinho, depois importe este arquivo com:",
        "--   psql \"<connection string do banco novo>\" -f backup.sql",
        "BEGIN;",
        "SET session_replication_role = replica;  -- ignora checagem de chaves estrangeiras durante a restauração",
        "",
    ]
    existing_tables = {
        row["table_name"] if "table_name" in row.keys() else row[0]
        for row in db.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema')"
        ).fetchall()
    } if _dbcompat.USE_POSTGRES else None

    for table in _FULL_DUMP_TABLES:
        if existing_tables is not None and table not in existing_tables:
            continue
        rows = db.execute(f"SELECT * FROM {table}").fetchall()
        lines.append(f"-- tabela: {table} ({len(rows)} linha(s))")
        lines.append(f"DELETE FROM {table};")
        for row in rows:
            cols = list(row.keys())
            values = ", ".join(_sql_literal(row[c]) for c in cols)
            col_list = ", ".join(cols)
            lines.append(f"INSERT INTO {table} ({col_list}) VALUES ({values});")
        if rows and "id" in rows[0].keys():
            lines.append(
                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {table}), 1), "
                f"(SELECT MAX(id) FROM {table}) IS NOT NULL);"
            )
        lines.append("")

    lines.append("SET session_replication_role = DEFAULT;")
    lines.append("COMMIT;")
    sql_text = "\n".join(lines)
    filename = f"backup_fmabc_eventos_{date.today().isoformat()}.sql"
    return send_file(
        io.BytesIO(sql_text.encode("utf-8")),
        as_attachment=True,
        download_name=filename,
        mimetype="application/sql",
    )


__all__ = [name for name in dict(globals()) if not name.startswith("__")]
