"""Testes unitários e de integração do widget Conky MX-Progress."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress.conky_status import format_kv, get_conky_status
from progress.constants import MASK_EVERY_DAY
from progress.services.container import AppContainer


REPO_ROOT = Path(__file__).resolve().parents[1]


class ConkyStatusTests(unittest.TestCase):
    def test_missing_db_returns_fallback_without_creating_files(self) -> None:
        base = Path(tempfile.mkdtemp(prefix="progress-conky-empty-"))
        try:
            missing = base / "nonexistent_profile"
            st = get_conky_status(profile_dir=missing)
            self.assertEqual(st["top"], "--")
            self.assertEqual(st["bottom"], "--")
            self.assertEqual(st["task"], "Progress")
            self.assertEqual(st["status"], "aguardando")
            self.assertEqual(st["pct"], 0)
            self.assertFalse(missing.exists())
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def test_active_focus_countdown_paused_expired_and_over_one_hour(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="progress-conky-focus-"))
        c = AppContainer(profile_dir=tmp, acquire_lock=True)
        try:
            act_id = c.routine.create_activity("Aula 4")
            t0 = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
            c.timer.start_focus(
                mode="countdown",
                activity_id=act_id,
                subject="Listening $HOME\n${cpu} com texto muito longo para testar corte",
                focus_minutes=50,
                break_minutes=10,
                now_utc=t0,
            )

            # Após 12m30s: restam 37m30s -> 25%
            db_before = c.paths.db_path.stat().st_mtime_ns
            st = get_conky_status(profile_dir=tmp, now_utc=t0 + timedelta(minutes=12, seconds=30))
            self.assertEqual(c.paths.db_path.stat().st_mtime_ns, db_before)
            self.assertEqual(st["top"], "37")
            self.assertEqual(st["bottom"], "30")
            self.assertEqual(st["badge"], "m")
            self.assertEqual(st["status"], "foco")
            self.assertEqual(st["bar_label"], "blc")
            self.assertEqual(st["pct"], 25)
            self.assertIn("Aula 4", st["task"])
            self.assertLessEqual(len(st["task"]), 22)
            # Nenhuma quebra de linha na saída kv mesmo com \n no assunto
            kv = format_kv(st)
            self.assertEqual(len(kv.splitlines()), 8)

            # Pausar aos 25m -> 25m00s restantes, 50%
            c.timer.pause(now_utc=t0 + timedelta(minutes=25))
            st_paused = get_conky_status(profile_dir=tmp, now_utc=t0 + timedelta(minutes=40))
            self.assertEqual(st_paused["top"], "25")
            self.assertEqual(st_paused["bottom"], "00")
            self.assertEqual(st_paused["status"], "pausa")
            self.assertEqual(st_paused["pct"], 50)

            # Retomar e expirar
            c.timer.resume(now_utc=t0 + timedelta(minutes=40))
            st_exp = get_conky_status(profile_dir=tmp, now_utc=t0 + timedelta(minutes=70))
            self.assertEqual(st_exp["top"], "00")
            self.assertEqual(st_exp["bottom"], "00")
            self.assertEqual(st_exp["status"], "concluído")
            self.assertEqual(st_exp["pct"], 100)

            # Sessão > 1h (110 min, após 1 min -> 01h49m)
            c.timer.reset(now_utc=t0 + timedelta(minutes=71))
            t1 = t0 + timedelta(minutes=72)
            c.timer.start_focus(
                mode="countdown",
                activity_id=act_id,
                focus_minutes=110,
                break_minutes=10,
                now_utc=t1,
            )
            st_long = get_conky_status(profile_dir=tmp, now_utc=t1 + timedelta(minutes=1))
            self.assertEqual(st_long["top"], "01")
            self.assertEqual(st_long["bottom"], "49")
            self.assertEqual(st_long["badge"], "h")

            # Leitura não modifica o banco
            db_after_writes = c.paths.db_path.stat().st_mtime_ns
            _ = get_conky_status(profile_dir=tmp, now_utc=t1 + timedelta(minutes=2))
            self.assertEqual(c.paths.db_path.stat().st_mtime_ns, db_after_writes)
        finally:
            c.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_stopwatch_and_break_states(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="progress-conky-sw-"))
        c = AppContainer(profile_dir=tmp, acquire_lock=True)
        try:
            t0 = datetime(2026, 12, 6, 14, 0, 0, tzinfo=timezone.utc)
            c.timer.start_focus(mode="stopwatch", subject="Revisão", now_utc=t0)
            st_sw = get_conky_status(profile_dir=tmp, now_utc=t0 + timedelta(minutes=4, seconds=5))
            self.assertEqual(st_sw["top"], "04")
            self.assertEqual(st_sw["bottom"], "05")
            self.assertEqual(st_sw["status"], "cronôm")
            self.assertEqual(st_sw["task"], "Revisão")
            self.assertEqual(st_sw["bar_label"], "dia")

            # Finalizar foco entrando em pausa pronta (break_ready)
            c.timer.finish_focus(now_utc=t0 + timedelta(minutes=10), enter_break=True, break_ready=True)
            st_ready = get_conky_status(profile_dir=tmp, now_utc=t0 + timedelta(minutes=10))
            self.assertEqual(st_ready["task"], "Descanso")
            self.assertEqual(st_ready["status"], "pronto")
            self.assertEqual(st_ready["bar_label"], "pau")
            self.assertEqual(st_ready["pct"], 0)

            # Iniciar descanso -> 3 min decorridos de 10 min
            c.timer.start_break(now_utc=t0 + timedelta(minutes=11))
            st_brk = get_conky_status(profile_dir=tmp, now_utc=t0 + timedelta(minutes=14))
            self.assertEqual(st_brk["top"], "07")
            self.assertEqual(st_brk["bottom"], "00")
            self.assertEqual(st_brk["status"], "descanso")
            self.assertEqual(st_brk["pct"], 30)

            # Descanso expirado
            st_brk_exp = get_conky_status(profile_dir=tmp, now_utc=t0 + timedelta(minutes=25))
            self.assertEqual(st_brk_exp["status"], "fim pausa")
            self.assertEqual(st_brk_exp["pct"], 100)
        finally:
            c.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_idle_blocks_selection_in_progress_and_completed(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="progress-conky-blocks-"))
        c = AppContainer(profile_dir=tmp, acquire_lock=True)
        try:
            tz = ZoneInfo(c.routine.timezone_name())
            local_ref = datetime(2026, 12, 6, 9, 15, 0, tzinfo=tz)
            utc_ref = local_ref.astimezone(timezone.utc)
            ref_date = local_ref.date()

            # Sem blocos configurados
            st_none = get_conky_status(profile_dir=tmp, now_utc=utc_ref)
            self.assertEqual(st_none["task"], "Sem blocos hoje")
            self.assertEqual(st_none["status"], "pronto")

            act_math = c.routine.create_activity("Matemática")
            act_eng = c.routine.create_activity("Aula 4")
            b1 = c.routine.create_block(
                title="Bloco 1",
                area="study",
                weekdays_mask=MASK_EVERY_DAY,
                start_minute=8 * 60,
                duration_minutes=50,
                focus_minutes=50,
                break_minutes=10,
                activity_id=act_math,
                effective_from=ref_date,
            )
            b2 = c.routine.create_block(
                title="Bloco 2",
                area="study",
                weekdays_mask=MASK_EVERY_DAY,
                start_minute=10 * 60,
                duration_minutes=50,
                focus_minutes=50,
                break_minutes=10,
                activity_id=act_eng,
                effective_from=ref_date,
            )

            # Às 09:15 local, o próximo bloco às 10:00 deve ser escolhido
            st_next = get_conky_status(profile_dir=tmp, now_utc=utc_ref)
            self.assertEqual(st_next["task"], "Aula 4")
            self.assertEqual(st_next["top"], "50")
            self.assertEqual(st_next["bottom"], "00")
            self.assertEqual(st_next["status"], "próx 10:00")
            self.assertEqual(st_next["meta"], "0/2")
            self.assertEqual(st_next["pct"], 0)

            # Sessão parcial no Bloco 1 (20 min feitos -> em curso, restam 30 min)
            c.study.record_session(
                local_date=ref_date,
                duration_minutes=20,
                block_id=b1,
                block_occurrence_date=ref_date,
                activity_id=act_math,
            )
            st_prog = get_conky_status(profile_dir=tmp, now_utc=utc_ref)
            self.assertEqual(st_prog["task"], "Matemática")
            self.assertEqual(st_prog["top"], "30")
            self.assertEqual(st_prog["bottom"], "00")
            self.assertEqual(st_prog["status"], "em curso")
            self.assertEqual(st_prog["meta"], "0/2")
            self.assertEqual(st_prog["pct"], 20)

            # Concluir os dois blocos
            c.study.record_session(
                local_date=ref_date,
                duration_minutes=30,
                block_id=b1,
                block_occurrence_date=ref_date,
                activity_id=act_math,
            )
            c.study.record_session(
                local_date=ref_date,
                duration_minutes=50,
                block_id=b2,
                block_occurrence_date=ref_date,
                activity_id=act_eng,
            )
            st_done = get_conky_status(profile_dir=tmp, now_utc=utc_ref)
            self.assertEqual(st_done["task"], "Meta concluída")
            self.assertEqual(st_done["status"], "feito")
            self.assertEqual(st_done["meta"], "2/2")
            self.assertEqual(st_done["pct"], 100)
        finally:
            c.close()
            shutil.rmtree(tmp, ignore_errors=True)

    @unittest.skipUnless(shutil.which("conky"), "conky não instalado")
    def test_real_conky_headless_renders_lua_and_bar(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="progress-conky-real-"))
        c = AppContainer(profile_dir=tmp, acquire_lock=True)
        try:
            act_id = c.routine.create_activity("Física")
            c.timer.start_focus(
                mode="countdown",
                activity_id=act_id,
                focus_minutes=40,
                break_minutes=10,
                now_utc=datetime.now(timezone.utc) - timedelta(minutes=10),
            )
            lua_path = REPO_ROOT / "data" / "conky" / "MX-Progress" / "lua" / "progress.lua"
            rc_path = tmp / "test-conkyrc"
            rc_path.write_text(
                f"""conky.config = {{
  out_to_x = false,
  out_to_console = true,
  total_run_times = 1,
  lua_load = "{lua_path}",
}};
conky.text = [[${{lua refresh}}top=${{lua top}}${{lua badge}}|task=${{lua task}}|bot=${{lua bottom}}|st=${{lua status}}${{lua meta_gap}}${{lua meta}}|bar=${{lua bar_label}} [${{lua_bar 6,50 pct}}] ${{lua pct_fmt}}% ]];
""",
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(REPO_ROOT / "src")
            env["PROGRESS_CONKY_CMD"] = f"{sys.executable} -m progress.conky_status --profile-dir {tmp}"
            res = subprocess.run(
                ["conky", "-c", str(rc_path)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("task=Física", res.stdout)
            self.assertIn("st=foco", res.stdout)
            self.assertIn("bar=blc [", res.stdout)
            self.assertIn("25%", res.stdout)
        finally:
            c.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_install_and_uninstall_conky_scripts_in_temp_home(self) -> None:
        fake_home = Path(tempfile.mkdtemp(prefix="progress-conky-home-"))
        try:
            env = {
                "PATH": os.environ["PATH"],
                "HOME": str(fake_home),
                "XDG_DATA_HOME": str(fake_home / ".local" / "share"),
                "XDG_CONFIG_HOME": str(fake_home / ".config"),
                "XDG_STATE_HOME": str(fake_home / ".local" / "state"),
            }
            install_conky = REPO_ROOT / "scripts" / "install_conky.sh"
            uninstall_conky = REPO_ROOT / "scripts" / "uninstall_conky.sh"

            # 1. Instalação limpa
            p1 = subprocess.run([str(install_conky), "--no-start"], env=env, capture_output=True, text=True)
            self.assertEqual(p1.returncode, 0, msg=p1.stderr)
            self.assertTrue((fake_home / ".conky" / "MX-Progress" / "MX-Progress-conkyrc").is_file())
            self.assertTrue((fake_home / ".conky" / "MX-Progress" / "lua" / "progress.lua").is_file())
            self.assertTrue((fake_home / ".local" / "bin" / "progress-conky-status").is_file())
            startup = fake_home / ".conky" / "conky-startup.sh"
            self.assertTrue(startup.is_file())
            sh_check = subprocess.run(["sh", "-n", str(startup)], capture_output=True, text=True)
            self.assertEqual(sh_check.returncode, 0, msg=sh_check.stderr)
            content = startup.read_text(encoding="utf-8")
            self.assertEqual(content.count("# BEGIN progress-conky"), 1)

            # 2. Preservar conky-startup.sh existente com outro Conky e exit 0 no final
            startup.write_text(
                '#!/bin/sh\nkillall conky\nconky -c "$HOME/.conky/Custom/rc" &\nexit 0\n',
                encoding="utf-8",
            )
            p2 = subprocess.run([str(install_conky), "--no-start"], env=env, capture_output=True, text=True)
            self.assertEqual(p2.returncode, 0, msg=p2.stderr)
            self.assertTrue((fake_home / ".conky" / "conky-startup.sh.bak").is_file())
            # Idempotência ao rodar novamente
            p3 = subprocess.run([str(install_conky), "--no-start"], env=env, capture_output=True, text=True)
            self.assertEqual(p3.returncode, 0, msg=p3.stderr)
            updated = startup.read_text(encoding="utf-8")
            self.assertEqual(updated.count("# BEGIN progress-conky"), 1)
            self.assertIn('conky -c "$HOME/.conky/Custom/rc" &', updated)
            self.assertLess(updated.index("# END progress-conky"), updated.rindex("exit 0"))
            self.assertEqual(subprocess.run(["sh", "-n", str(startup)]).returncode, 0)

            # 3. Desinstalação preserva Conky anterior do usuário
            p4 = subprocess.run([str(uninstall_conky)], env=env, capture_output=True, text=True)
            self.assertEqual(p4.returncode, 0, msg=p4.stderr)
            self.assertFalse((fake_home / ".conky" / "MX-Progress").exists())
            final_text = startup.read_text(encoding="utf-8")
            self.assertNotIn("progress-conky", final_text)
            self.assertIn('conky -c "$HOME/.conky/Custom/rc" &', final_text)
            self.assertEqual(subprocess.run(["sh", "-n", str(startup)]).returncode, 0)
        finally:
            shutil.rmtree(fake_home, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
