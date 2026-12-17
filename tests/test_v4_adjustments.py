"""Testes abrangentes para Progress v4: Rotina->Editar, remoção Projetos/Kanban, Hoje reorganizado e Treinos simplificado."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress import SUPPORTED_SCHEMA_VERSION
from progress.constants import EXAMPLE_STUDY_SCHEDULE, MASK_EVERY_DAY
from progress.domain.dates import utc_now_iso
from progress.services.container import AppContainer
from progress.storage.db import DatabaseManager
from progress.storage.migrations import MIGRATIONS, run_migrations
from progress.ui.views.today_view import classify_study_period


def _run_broadway(script_body: str, port: int, display: str) -> str:
    proc = subprocess.Popen(
        ["gtk4-broadwayd", display, "-p", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.45)
    try:
        env = os.environ.copy()
        env["GDK_BACKEND"] = "broadway"
        env["BROADWAY_DISPLAY"] = display
        env["GSK_RENDERER"] = "cairo"
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        res = subprocess.run(
            [sys.executable, "-c", script_body],
            env=env,
            capture_output=True,
            text=True,
            timeout=25,
        )
        if res.returncode != 0:
            raise AssertionError(f"GTK4 subprocess failed ({res.returncode}):\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
        return res.stdout
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()


class RoutineV4RegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-v4-rot-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_duplicate_edit_series_workout_goal_and_missing_20h_block(self) -> None:
        today = self.c.routine.today()
        act_id = self.c.routine.create_activity("Estudo Base")

        # Criar bloco às 19:00 e duplicar
        orig_id = self.c.routine.create_block(
            title="Estudo Base",
            area="study",
            weekdays_mask=MASK_EVERY_DAY,
            start_minute=19 * 60,
            duration_minutes=50,
            activity_id=act_id,
            default_detail="Revisão",
            effective_from=today - timedelta(days=7),
            focus_minutes=50,
            break_minutes=10,
        )
        dup_id = self.c.routine.duplicate_block(orig_id)
        self.assertNotEqual(orig_id, dup_id)

        # Editar cópia para 20:00 e verificar original preservado em 19:00
        self.c.routine.update_block_fields(
            dup_id,
            title="Estudo Base",
            start_minute=20 * 60,
            duration_minutes=50,
            focus_minutes=50,
            break_minutes=10,
            weekdays_mask=MASK_EVERY_DAY,
            activity_id=act_id,
            default_detail="Aula 5",
        )

        # Reabrir container para confirmar persistência em SQLite
        self.c.close()
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)
        blocks_by_id = {int(b["id"]): b for b in self.c.routine.list_blocks()}
        self.assertEqual(blocks_by_id[orig_id]["start_minute"], 19 * 60)
        self.assertEqual(blocks_by_id[dup_id]["start_minute"], 20 * 60)
        self.assertEqual(blocks_by_id[dup_id]["default_detail"], "Aula 5")

        # Edição de série a partir de data futura preserva passado
        future_d = today + timedelta(days=3)
        split_id = self.c.routine.edit_block_series(
            dup_id,
            from_date=future_d,
            title="Estudo Base",
            area="study",
            weekdays_mask=MASK_EVERY_DAY,
            start_minute=20 * 60 + 30,
            duration_minutes=60,
            activity_id=act_id,
            counts_as_study=True,
            only_this_date=False,
        )
        self.assertNotEqual(split_id, dup_id)
        old_blk = next(b for b in self.c.routine.list_blocks() if int(b["id"]) == dup_id)
        new_blk = next(b for b in self.c.routine.list_blocks() if int(b["id"]) == split_id)
        self.assertEqual(old_blk["effective_until"], (future_d - timedelta(days=1)).isoformat())
        self.assertEqual(new_blk["effective_from"], future_d.isoformat())
        self.assertEqual(new_blk["start_minute"], 20 * 60 + 30)

        # Editar apenas uma data específica grava exceção sem alterar os demais dias
        tomorrow = today + timedelta(days=1)
        day_after = today + timedelta(days=2)
        self.c.routine.edit_block_series(
            orig_id,
            from_date=tomorrow,
            title="Estudo Base",
            area="study",
            weekdays_mask=MASK_EVERY_DAY,
            start_minute=21 * 60,
            duration_minutes=40,
            activity_id=act_id,
            only_this_date=True,
        )
        ov_tomorrow = self.c.today.get_day_overview(tomorrow)
        blk_tomorrow = next(b for b in ov_tomorrow["study_blocks"] if int(b["block_id"]) == orig_id)
        self.assertEqual(blk_tomorrow["start_minute"], 21 * 60)
        self.assertEqual(blk_tomorrow["planned_minutes"], 40)

        ov_day_after = self.c.today.get_day_overview(day_after)
        blk_day_after = next(b for b in ov_day_after["study_blocks"] if int(b["block_id"]) == orig_id)
        self.assertEqual(blk_day_after["start_minute"], 19 * 60)
        self.assertEqual(blk_day_after["planned_minutes"], 50)

        # Metas semanais de treino são independentes da grade de estudos
        self.c.routine.set_workout_weekly_goal(4, 2, effective_from=today, enabled=True)
        ws = self.c.body.get_workout_week_summary(today)
        self.assertEqual((ws["calisthenics_goal"], ws["cardio_goal"]), (4, 2))

        # apply_10_study_blocks: com 9 blocos padrão existentes, inclui só o de 19:50 sem duplicar os 9
        for b in self.c.routine.list_blocks():
            if b["area"] == "study":
                self.c.routine.delete_block(int(b["id"]), from_date=today - timedelta(days=30))
        for idx, (_, sm, _, focus, pause) in enumerate(EXAMPLE_STUDY_SCHEDULE[:-1], start=1):
            self.c.routine.create_block(
                title=f"Bloco {idx}",
                area="study",
                weekdays_mask=MASK_EVERY_DAY,
                start_minute=sm,
                duration_minutes=focus,
                focus_minutes=focus,
                break_minutes=pause,
                effective_from=today,
            )
        summary = self.c.routine.apply_8_study_blocks(
            weekdays_mask=MASK_EVERY_DAY,
            effective_from=today,
            replace_conflicts=False,
        )
        self.assertEqual(len(summary["created_ids"]), 1)
        active_study = [b for b in self.c.routine.list_blocks(include_paused=False) if b["area"] == "study"]
        self.assertEqual(len(active_study), 10)
        self.assertIn(19 * 60 + 50, [b["start_minute"] for b in active_study])

    def test_routine_edit_dialog_validation_cancel_and_save_broadway(self) -> None:
        today = self.c.routine.today()
        fso_id = self.c.routine.create_activity("Aula 1")
        self.c.routine.create_block(
            title="A1",
            area="study",
            weekdays_mask=MASK_EVERY_DAY,
            start_minute=19 * 60,
            duration_minutes=50,
            focus_minutes=50,
            break_minutes=10,
            activity_id=fso_id,
            default_detail="Descrição Inicial",
            effective_from=today,
        )
        self.c.close()

        script = f"""
import sys, traceback, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp
from progress.ui.widgets.activity_selector import Time24hControl

app = ProgressGtkApp(profile_dir=Path({str(self.tmp)!r}))

def find_widgets(root, pred, out=None):
    if out is None:
        out = []
    if pred(root):
        out.append(root)
    ch = root.get_first_child()
    while ch is not None:
        find_widgets(ch, pred, out)
        ch = ch.get_next_sibling()
    return out

def on_activate(a):
    exit_code = 0
    try:
        win = a.window
        win.navigate_to("routine")
        edit_btns = find_widgets(win.routine_view, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Editar")
        assert len(edit_btns) >= 1, "Botão Editar não encontrado"
        edit_btns[0].emit("clicked")

        modals = [w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible()]
        assert len(modals) == 1, f"Modal de edição não abriu: {{modals}}"
        dlg = modals[0]

        # Sem Tipo ou Nome do bloco no formulário
        lbls = [l.get_text() for l in find_widgets(dlg, lambda w: isinstance(w, Gtk.Label))]
        assert not any("Nome do bloco" in txt or txt.startswith("Tipo") for txt in lbls), f"Campos antigos ainda visíveis: {{lbls}}"

        entries = find_widgets(dlg, lambda w: isinstance(w, Gtk.Entry))
        detail_entry = next(e for e in entries if e.get_text() == "Descrição Inicial")
        time_ctrls = find_widgets(dlg, lambda w: isinstance(w, Time24hControl))
        assert len(time_ctrls) == 2
        start_ctrl, end_ctrl = time_ctrls[0], time_ctrls[1]
        save_btn = next(b for b in find_widgets(dlg, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Salvar alterações"))
        cancel_btn = next(b for b in find_widgets(dlg, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Cancelar"))

        detail_entry.set_text("Descrição Não Salva")
        end_ctrl.set_minute(18 * 60)  # Fim <= Início (19:00) -> inválido
        save_btn.emit("clicked")
        assert dlg.get_visible(), "Diálogo deveria permanecer aberto em fim <= início"
        assert detail_entry.get_text() == "Descrição Não Salva", "Texto digitado deveria ser preservado"
        errs = find_widgets(
            dlg,
            lambda w: isinstance(w, Gtk.Label)
            and any(k in w.get_text().lower() for k in ("fim", "início", "horário", "inválid")),
        )
        assert len(errs) >= 1, "Erro inline de horário esperado"

        cancel_btn.emit("clicked")
        assert len(a.container.routine.list_blocks()) == 1
        assert a.container.routine.list_blocks()[0]["default_detail"] == "Descrição Inicial"

        # Reabrir, editar para 20:00–20:50 e salvar sem duplicação
        edit_btns = find_widgets(win.routine_view, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Editar")
        edit_btns[0].emit("clicked")
        dlg2 = [w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible()][0]
        entries2 = find_widgets(dlg2, lambda w: isinstance(w, Gtk.Entry))
        det2 = next(e for e in entries2 if e.get_text() == "Descrição Inicial")
        t2 = find_widgets(dlg2, lambda w: isinstance(w, Time24hControl))
        save2 = next(b for b in find_widgets(dlg2, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Salvar alterações"))

        det2.set_text("Descrição Editada UI")
        t2[0].set_minute(20 * 60)
        t2[1].set_minute(20 * 60 + 50)
        save2.emit("clicked")
        blks = a.container.routine.list_blocks()
        assert len(blks) == 1, f"Duplicação ao salvar: {{len(blks)}}"
        assert blks[0]["default_detail"] == "Descrição Editada UI"
        assert blks[0]["start_minute"] == 20 * 60
        assert blks[0]["duration_minutes"] == 50
        print("ROUTINE_EDIT_UI_OK", flush=True)
    except Exception:
        traceback.print_exc()
        exit_code = 1
    finally:
        a.quit()
        if exit_code:
            sys.exit(exit_code)

app.connect("activate", lambda a: GLib.idle_add(lambda: (on_activate(a), False)[-1]))
app.run(None)
"""
        out = _run_broadway(script, port=8110, display=":30")
        self.assertIn("ROUTINE_EDIT_UI_OK", out)


class ProjectsRemovalAndMigrationV4Tests(unittest.TestCase):
    def _build_v3_database(self, db_path: Path, today: date) -> dict[str, int]:
        db = DatabaseManager(db_path)
        try:
            run_migrations(db, migrations_override=MIGRATIONS[:3])
            now = utc_now_iso()
            with db.transaction() as conn:
                conn.execute(
                    "INSERT INTO activities(name, is_default, archived) VALUES (?,1,0)",
                    ("Programação",),
                )
                act_prog = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
                conn.execute(
                    "INSERT INTO activities(name, is_default, archived) VALUES (?,0,0)",
                    ("Aula 4",),
                )
                act_eng = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])

                conn.execute(
                    "INSERT INTO projects(kind, name, description, counts_as_study, archived, created_at_utc) VALUES ('project',?,?,1,0,?)",
                    ("Aula 2", "Pesquisa PIBIC", now),
                )
                proj_ic = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
                conn.execute(
                    "INSERT INTO projects(kind, name, description, counts_as_study, archived, created_at_utc) VALUES ('project',?,?,1,0,?)",
                    ("Aula 4", "Projeto antigo homônimo", now),
                )
                proj_eng = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])

                future_due = (today + timedelta(days=5)).isoformat()
                conn.execute(
                    """
                    INSERT INTO tasks(project_id, title, description, status, previous_status, position, due_date, completed_at_utc, created_at_utc)
                    VALUES (?, ?, ?, 'doing', 'doing', 0, ?, NULL, ?)
                    """,
                    (
                        proj_ic,
                        "Escrever capítulo",
                        "Entregar revisão bibliográfica",
                        future_due,
                        now,
                    ),
                )
                task_ic = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
                conn.execute(
                    "INSERT INTO task_checklist_items(task_id, text, done, position) VALUES (?, ?, 0, 0)",
                    (task_ic, "Revisar citações"),
                )

                # 3 sessões somando 120 + 60 + 45 = 225 min
                for idx, (mins, pid, aid, tid, subj) in enumerate(
                    [
                        (120, proj_ic, None, task_ic, ""),
                        (60, proj_eng, None, None, "Grammar"),
                        (45, None, act_eng, None, "Conversation"),
                    ]
                ):
                    conn.execute(
                        """
                        INSERT INTO study_sessions(local_date, duration_minutes, project_id, activity_id, subject, task_id, tz_name, idempotency_key, created_at_utc)
                        VALUES (?,?,?,?,?,?,?,?,?)
                        """,
                        (today.isoformat(), mins, pid, aid, subj, tid, "America/Sao_Paulo", f"v3-s-{idx}", now),
                    )

                # Cadernos, páginas, metas, rotina, vínculos e selos
                conn.execute(
                    "INSERT INTO notebooks(name, archived, position, created_at_utc) VALUES (?,0,0,?)",
                    ("Caderno V3", now),
                )
                nb_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
                conn.execute(
                    "INSERT INTO notes(title, body_markdown, notebook_id, paper_type, canvas_json, created_at_utc, updated_at_utc) VALUES (?,?,?,'plain','',?,?)",
                    ("Nota V3", "Conteúdo", nb_id, now, now),
                )
                nid = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])

                conn.execute(
                    "INSERT INTO area_goals(area, effective_from, weekdays_mask, target_value, unit, enabled, created_at_utc) VALUES (?,?,?,?,?,?,?)",
                    ("study", today.isoformat(), MASK_EVERY_DAY, 240, "minutes", 1, now),
                )
                conn.execute(
                    "INSERT INTO routine_blocks(series_group_id, title, area, weekdays_mask, start_minute, duration_minutes, focus_minutes, break_minutes, project_id, counts_as_study, effective_from, created_at_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("sg-v3-ic", "Bloco IC", "study", MASK_EVERY_DAY, 540, 50, 50, 10, proj_ic, 1, today.isoformat(), now),
                )
                conn.execute("INSERT INTO note_links(note_id, entity_type, entity_id) VALUES (?,?,?)", (nid, "project", str(proj_ic)))
                conn.execute("INSERT INTO note_links(note_id, entity_type, entity_id) VALUES (?,?,?)", (nid, "journal_date", today.isoformat()))

                conn.execute(
                    "INSERT INTO badges(badge_key, kind, title, description, earned_date, evidence_json, revoked) VALUES (?,?,?,?,?,?,0)",
                    (f"tier:hours:proj:{proj_ic}:I", "achievement", "IC Selo I", "Selo legado IC", "2026-01-10", '{"hours":10}',),
                )
                conn.execute(
                    "INSERT INTO badges(badge_key, kind, title, description, earned_date, evidence_json, revoked) VALUES (?,?,?,?,?,?,0)",
                    ("tier:hours:act:programacao:I", "achievement", "Prog Selo I", "Selo legado Prog", "2026-01-05", '{"hours":5}',),
                )
                return {"proj_ic": proj_ic, "proj_eng": proj_eng, "act_prog": act_prog, "act_eng": act_eng, "task_ic": task_ic}
        finally:
            db.close()

    def test_v3_to_v4_migration_integrity_backup_restore_and_optin_deadlines(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="progress-v3v4-"))
        c: AppContainer | None = None
        try:
            today = date.today()
            db_path = tmp / "data" / "progress.db"
            ids = self._build_v3_database(db_path, today)

            # Criar também um backup ZIP v3 autêntico (snapshot consistente sem WAL) antes de migrar
            prefs_path = tmp / "config" / "preferences.json"
            prefs_path.parent.mkdir(parents=True, exist_ok=True)
            prefs_path.write_text('{"timezone": "America/Sao_Paulo"}', encoding="utf-8")
            snap_db = tmp / "v3_snapshot.db"
            db_snap_mgr = DatabaseManager(db_path)
            try:
                db_snap_mgr.backup_to(snap_db)
            finally:
                db_snap_mgr.close()

            bkp_zip = tmp / "v3-backup.zip"
            db_sha = hashlib.sha256(snap_db.read_bytes()).hexdigest()
            pr_sha = hashlib.sha256(prefs_path.read_bytes()).hexdigest()
            manifest = {
                "format": "progress-backup-v1",
                "app_version": "0.3.0",
                "schema_version": 3,
                "created_at_utc": utc_now_iso(),
                "db_sha256": db_sha,
                "prefs_sha256": pr_sha,
            }
            with zipfile.ZipFile(bkp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(snap_db, arcname="progress.db")
                zf.write(prefs_path, arcname="preferences.json")
                zf.writestr("manifest.json", json.dumps(manifest))

            # Abrir AppContainer -> migra v3 -> v4 -> v5
            c = AppContainer(profile_dir=tmp, acquire_lock=True)
            self.assertEqual(c.db.get_schema_version(), SUPPORTED_SCHEMA_VERSION)
            lvl_before_remigrate, _ = c.game.compute_xp_and_level(today)

            with c.db.read() as conn:
                arch = conn.execute("SELECT payload_json FROM legacy_projects_archive").fetchall()
                self.assertEqual(len(arch), 1)
                arch_payload = json.loads(arch[0]["payload_json"])
                self.assertEqual(len(arch_payload["projects"]), 2)
                self.assertEqual(len(arch_payload["tasks"]), 1)
                self.assertEqual(len(arch_payload["task_checklist_items"]), 1)

                total_min = conn.execute("SELECT COALESCE(SUM(duration_minutes),0) FROM study_sessions").fetchone()[0]
                self.assertEqual(total_min, 225)
                notes_cnt = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
                self.assertEqual(notes_cnt, 1)
                goal_val = conn.execute("SELECT target_value FROM area_goals WHERE area='study'").fetchone()[0]
                self.assertEqual(goal_val, 240)

                # Conflito de nome: projeto "Aula 4" virou "Aula 4 (legado)" com needs_review = 1
                acts = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM activities").fetchall()}
                self.assertIn("Aula 2", acts)
                self.assertIn("Aula 4", acts)
                self.assertIn("Aula 4 (legado)", acts)

                sess_rows = [dict(r) for r in conn.execute("SELECT * FROM study_sessions ORDER BY id").fetchall()]
                self.assertEqual(sess_rows[0]["activity_id"], int(acts["Aula 2"]["id"]))
                self.assertIn("Escrever capítulo", sess_rows[0]["subject"])
                self.assertEqual(sess_rows[1]["activity_id"], int(acts["Aula 4 (legado)"]["id"]))
                self.assertEqual(sess_rows[1]["needs_review"], 1)
                self.assertEqual(sess_rows[2]["activity_id"], ids["act_eng"])
                self.assertEqual(sess_rows[2]["needs_review"], 0)

                # note_links antigos de projeto/task limpos; journal_date preservado
                nl_types = {r["entity_type"] for r in conn.execute("SELECT entity_type FROM note_links").fetchall()}
                self.assertNotIn("project", nl_types)
                self.assertNotIn("task", nl_types)
                self.assertIn("journal_date", nl_types)

                # Selos preservados com chave de atividade e programação unificada
                badges = {r["badge_key"]: dict(r) for r in conn.execute("SELECT * FROM badges").fetchall()}
                ic_act_id = int(acts["Aula 2"]["id"])
                self.assertIn(f"tier:hours:act:{ic_act_id}:I", badges)
                self.assertEqual(badges[f"tier:hours:act:{ic_act_id}:I"]["earned_date"], "2026-01-10")
                self.assertIn(f"tier:hours:act:{ids['act_prog']}:I", badges)
                self.assertEqual(badges[f"tier:hours:act:{ids['act_prog']}:I"]["earned_date"], "2026-01-05")
                self.assertNotIn(f"tier:hours:proj:{ids['proj_ic']}:I", badges)

            # Idempotência ao re-executar run_migrations
            run_migrations(c.db)
            self.assertEqual(c.game.compute_xp_and_level(today)[0].total_xp, lvl_before_remigrate.total_xp)
            with c.db.read() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM legacy_projects_archive").fetchone()[0], 1)

            # Soma por atividade com detalhes distintos
            c.study.record_session(today, 25, activity_id=int(acts["Aula 2"]["id"]), subject="Revisão")
            totals = c.study.summarize_totals(today, today)
            self.assertEqual(totals["by_activity"]["Aula 2"], 145)

            # Prazos legados pendentes -> converter opt-in sem duplicar
            pending = c.calendar.list_pending_legacy_deadlines(today)
            self.assertEqual(len(pending), 1)
            created_ev = c.calendar.convert_legacy_deadlines_to_events([pending[0]["id"]])
            self.assertEqual(len(created_ev), 1)
            self.assertEqual(len(c.calendar.list_pending_legacy_deadlines(today)), 0)
            self.assertEqual(len(c.calendar.convert_legacy_deadlines_to_events([pending[0]["id"]])), 0)

            # Restaurar backup v3 sobre base atual e confirmar re-migração automática para o esquema atual
            c.backup.restore_backup(bkp_zip)
            self.assertEqual(c.db.get_schema_version(), SUPPORTED_SCHEMA_VERSION)
            with c.db.read() as conn:
                self.assertEqual(conn.execute("SELECT COALESCE(SUM(duration_minutes),0) FROM study_sessions").fetchone()[0], 225)
        finally:
            if c is not None:
                c.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_no_projects_nav_and_evolution_quadrant_estudos_broadway(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="progress-ui-v4-"))
        try:
            script = f"""
import sys, traceback, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp
from progress.services.demo_service import populate_demo_profile

app = ProgressGtkApp(profile_dir=Path({str(tmp)!r}))

def find_labels(root, out=None):
    if out is None:
        out = []
    if isinstance(root, Gtk.Label):
        out.append(root.get_text())
    ch = root.get_first_child()
    while ch is not None:
        find_labels(ch, out)
        ch = ch.get_next_sibling()
    return out

def on_activate(a):
    exit_code = 0
    try:
        win = a.window
        populate_demo_profile(a.container)
        assert "projects" not in win.views
        assert "projects" not in win._nav_buttons
        win.navigate_to("projects")
        assert win.current_page == "today"
        win.navigate_to("evolution")
        lbls = find_labels(win.evolution_view)
        assert any("Estudos" in l for l in lbls), "Quadrante Estudos ausente em Evolução"
        assert not any("Kanban" in l for l in lbls), "Kanban encontrado em Evolução"
        print("V4_NAV_EVOL_OK", flush=True)
    except Exception:
        traceback.print_exc()
        exit_code = 1
    finally:
        a.quit()
        if exit_code:
            sys.exit(exit_code)

app.connect("activate", lambda a: GLib.idle_add(lambda: (on_activate(a), False)[-1]))
app.run(None)
"""
            out = _run_broadway(script, port=8111, display=":31")
            self.assertIn("V4_NAV_EVOL_OK", out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TodayReorgV4Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-v4-today-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_period_classification_priority_dedup_empty_plan_and_override_totals(self) -> None:
        self.assertEqual(classify_study_period(659), "morning")    # 10:59
        self.assertEqual(classify_study_period(660), "morning")    # 11:00
        self.assertEqual(classify_study_period(720), "afternoon")  # 12:00
        self.assertEqual(classify_study_period(1079), "afternoon") # 17:59
        self.assertEqual(classify_study_period(1080), "evening")   # 18:00
        self.assertEqual(classify_study_period(None), "evening")

        today = self.c.routine.today()
        # Evento prioritário às 14:00 deve aparecer exatamente 1 vez em day_activities
        self.c.calendar.create_event(
            title="Reunião 14h",
            start_date=today,
            start_minute=14 * 60,
            end_minute=15 * 60,
            priority=True,
        )
        ov0 = self.c.today.get_day_overview(today)
        hits = [it for it in ov0["day_activities"] if it["title"] == "Reunião 14h"]
        self.assertEqual(len(hits), 1)

        # Criar 7 blocos de rotina
        b_ids: list[int] = []
        for idx, sm in enumerate([8 * 60, 9 * 60, 10 * 60, 11 * 60, 14 * 60, 15 * 60, 16 * 60], start=1):
            b_ids.append(
                self.c.routine.create_block(
                    title=f"Bloco {idx}",
                    area="study",
                    weekdays_mask=MASK_EVERY_DAY,
                    start_minute=sm,
                    duration_minutes=50,
                    focus_minutes=50,
                    break_minutes=10,
                    effective_from=today,
                )
            )

        # Planejamento vazio explícito para o dia permanece vazio
        self.c.today.apply_day_study_plan(today, [])
        ov_empty = self.c.today.get_day_overview(today)
        self.assertEqual([b for b in ov_empty["study_blocks"] if b["included_in_goal"]], [])
        self.assertEqual(ov_empty["daily_study_summary"]["planned_focus_minutes"], 0)

        # Selecionar 7 blocos de 50 min -> 350 min
        self.c.today.apply_day_study_plan(today, b_ids)
        ov_7 = self.c.today.get_day_overview(today)
        self.assertEqual(len([b for b in ov_7["study_blocks"] if b["included_in_goal"]]), 7)
        self.assertEqual(ov_7["daily_study_summary"]["planned_focus_minutes"], 350)

        # Reduzir 1 bloco para 30 min só hoje -> 330 min sem alterar template da rotina
        self.c.today.apply_day_study_plan(today, b_ids, focus_minutes_by_block={b_ids[0]: 30})
        ov_adj = self.c.today.get_day_overview(today)
        self.assertEqual(ov_adj["daily_study_summary"]["planned_focus_minutes"], 330)
        tpl0 = next(b for b in self.c.routine.list_blocks() if int(b["id"]) == b_ids[0])
        self.assertEqual(tpl0["focus_minutes"], 50)


class WorkoutsV5SimplifiedTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-v5-wk-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_workout_modalities_and_removed_workouts_nav_broadway(self) -> None:
        today = self.c.routine.today()
        self.c.body.toggle_workout_modality(today, "calisthenics", True)
        self.c.body.toggle_workout_modality(today, "rope", True)
        self.c.close()

        script = f"""
import sys, traceback, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp

app = ProgressGtkApp(profile_dir=Path({str(self.tmp)!r}))

def find_widgets(root, pred, out=None):
    if out is None:
        out = []
    if pred(root):
        out.append(root)
    ch = root.get_first_child()
    while ch is not None:
        find_widgets(ch, pred, out)
        ch = ch.get_next_sibling()
    return out

def on_activate(a):
    exit_code = 0
    try:
        win = a.window
        assert "workouts" not in win.views
        assert not hasattr(win, "workouts_view")
        win.navigate_to("workouts")
        assert win.current_page == "today"
        lbls = [w.get_text() for w in find_widgets(win.today_view, lambda w: isinstance(w, Gtk.Label))]
        assert any("Calistenia 1/3" in txt and "Cardio 1/3" in txt for txt in lbls)
        print("WORKOUTS_UI_V5_OK", flush=True)
    except Exception:
        traceback.print_exc()
        exit_code = 1
    finally:
        a.quit()
        if exit_code:
            sys.exit(exit_code)

app.connect("activate", lambda a: GLib.idle_add(lambda: (on_activate(a), False)[-1]))
app.run(None)
"""
        out = _run_broadway(script, port=8112, display=":32")
        self.assertIn("WORKOUTS_UI_V5_OK", out)


class JournalRemovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-v4-noj-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_legacy_journal_data_preserved_and_sleep_intact(self) -> None:
        from datetime import datetime, time
        from zoneinfo import ZoneInfo

        today = self.c.routine.today()
        tz = ZoneInfo(self.c.routine.timezone_name())
        with self.c.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO journal_entries(local_date, body, is_draft, created_at_utc, updated_at_utc)
                VALUES (?, 'Reflexão antiga preservada', 0, ?, ?)
                """,
                (today.isoformat(), utc_now_iso(), utc_now_iso()),
            )
            conn.execute(
                """
                INSERT INTO journal_daily_checkins(local_date, mood, energy, good_items_json, reflection, updated_at_utc)
                VALUES (?, 5, 4, '["Música"]', 'Dia bom legado', ?)
                """,
                (today.isoformat(), utc_now_iso()),
            )

        sleep_id, _ = self.c.body.log_sleep(
            datetime.combine(today - timedelta(days=1), time(23, 0), tzinfo=tz),
            datetime.combine(today, time(7, 0), tzinfo=tz),
            readiness_rating=4,
            allow_overlap=True,
        )
        # Registro de sono sem readiness_rating continua funcionando, e meta de sono em Rotina preservada
        sleep_id_2, _ = self.c.body.log_sleep(
            datetime.combine(today - timedelta(days=2), time(23, 30), tzinfo=tz),
            datetime.combine(today - timedelta(days=1), time(7, 0), tzinfo=tz),
            allow_overlap=True,
        )
        self.c.routine.set_sleep_goal(480, effective_from=today, enabled=True)
        self.assertEqual(self.c.routine.get_sleep_goal_for_date(today), 480)
        self.assertFalse(hasattr(self.c, "knowledge"))

        # Reabrir e validar backup/restauração preservando dados históricos no SQLite
        bkp = self.c.backup.create_backup(self.tmp / "backups")
        self.c.close()
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

        tmp_restore = Path(tempfile.mkdtemp(prefix="progress-v4-noj-res-"))
        c2: AppContainer | None = None
        try:
            c2 = AppContainer(profile_dir=tmp_restore, acquire_lock=True)
            c2.backup.restore_backup(bkp)
            with c2.db.read() as conn:
                je = conn.execute("SELECT body FROM journal_entries WHERE local_date = ?", (today.isoformat(),)).fetchone()
                jc = conn.execute("SELECT mood, energy, reflection FROM journal_daily_checkins WHERE local_date = ?", (today.isoformat(),)).fetchone()
                sl = conn.execute("SELECT readiness_rating, duration_minutes FROM sleep_logs WHERE id = ?", (sleep_id,)).fetchone()
                sl2 = conn.execute("SELECT readiness_rating, duration_minutes FROM sleep_logs WHERE id = ?", (sleep_id_2,)).fetchone()
            self.assertEqual(je["body"], "Reflexão antiga preservada")
            self.assertEqual(jc["mood"], 5)
            self.assertEqual(jc["energy"], 4)
            self.assertEqual(jc["reflection"], "Dia bom legado")
            self.assertEqual(sl["readiness_rating"], 4)
            self.assertEqual(sl["duration_minutes"], 480)
            self.assertIsNone(sl2["readiness_rating"])
            self.assertEqual(sl2["duration_minutes"], 450)
        finally:
            if c2 is not None:
                c2.close()
            shutil.rmtree(tmp_restore, ignore_errors=True)

    def test_journal_removed_across_ui_nav_and_dialogs_broadway(self) -> None:
        self.c.close()
        script = f"""
import sys, traceback, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp

app = ProgressGtkApp(profile_dir=Path({str(self.tmp)!r}))

def find_widgets(root, pred, out=None):
    if out is None:
        out = []
    if pred(root):
        out.append(root)
    ch = root.get_first_child()
    while ch is not None:
        find_widgets(ch, pred, out)
        ch = ch.get_next_sibling()
    return out

def on_activate(a):
    exit_code = 0
    try:
        win = a.window
        assert "journal" not in win.views
        assert "journal" not in win._nav_buttons
        sb_labels = [w.get_text() for w in find_widgets(win.sidebar, lambda w: isinstance(w, Gtk.Label))]
        assert "Diário" not in sb_labels
        assert "Cadernos de estudo" not in sb_labels
        assert "Treinos" not in sb_labels

        win.navigate_to("journal")
        assert win.current_page == "today"

        # DayDetailDialog não tem botão Abrir no Diário
        win.open_day_detail(a.container.routine.today())
        modals = [w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible()]
        assert len(modals) == 1
        dd_btns = [b.get_label() for b in find_widgets(modals[0], lambda w: isinstance(w, Gtk.Button))]
        assert "Abrir no Diário" not in dd_btns
        modals[0].close()

        # Diálogo de sono em Hoje não tem Disposição
        win.today_view._open_sleep_dialog()
        sleep_modals = [w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible()]
        assert len(sleep_modals) == 1
        sleep_lbls = [l.get_text().lower() for l in find_widgets(sleep_modals[0], lambda w: isinstance(w, Gtk.Label))]
        assert not any("disposição" in txt for txt in sleep_lbls)
        sleep_modals[0].close()

        # Diálogo de estudo em Hoje não tem nota de diário
        win.today_view._open_block_register_dialog(None)
        study_modals = [w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible()]
        assert len(study_modals) == 1
        placeholders = [(e.get_placeholder_text() or "").lower() for e in find_widgets(study_modals[0], lambda w: isinstance(w, Gtk.Entry))]
        assert not any("diário" in ph for ph in placeholders)
        study_modals[0].close()

        print("JOURNAL_REMOVAL_UI_OK", flush=True)
    except Exception:
        traceback.print_exc()
        exit_code = 1
    finally:
        a.quit()
        if exit_code:
            sys.exit(exit_code)

app.connect("activate", lambda a: GLib.idle_add(lambda: (on_activate(a), False)[-1]))
app.run(None)
"""
        out = _run_broadway(script, port=8113, display=":33")
        self.assertIn("JOURNAL_REMOVAL_UI_OK", out)


if __name__ == "__main__":
    unittest.main()
