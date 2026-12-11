from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[3]
RUST = ROOT / "rdt_connect/src-tauri/src/main.rs"


class FirstStartTauriCancellationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = RUST.read_text(encoding="utf-8")
        start = cls.source.index(
            "fn ensure_windows_linux_first_start_benchmark("
        )
        end = cls.source.index("\nfn start_backend_blocking(", start)
        cls.first_start = cls.source[start:end]

    def test_first_start_budget_begins_before_native_preflight(self):
        start = self.source.index("fn start_backend_blocking(")
        end = self.source.index("\nfn start_backend_blocking_with_options(", start)
        block = self.source[start:end]

        session_deadline_at = block.index(
            "Instant::now() + FIRST_START_SESSION_BUDGET"
        )
        work_deadline_at = block.index("let first_start_work_deadline =")
        self.assertIn(
            "first_start_session_deadline - FIRST_START_NATIVE_CLEANUP_RESERVE",
            block,
        )
        launcher_at = block.index("ensure_windows_linux_first_start_benchmark(")
        self.assertLess(session_deadline_at, work_deadline_at)
        self.assertLess(work_deadline_at, launcher_at)

        self.assertIn("work_deadline: Instant", self.first_start)
        self.assertIn("cleanup_deadline: Instant", self.first_start)
        self.assertIn(
            "work_deadline.saturating_duration_since(Instant::now())",
            self.first_start,
        )
        self.assertRegex(
            self.first_start,
            r'command\.env\(\s*"RDT_BENCHMARK_SESSION_TIMEOUT_SECONDS"',
        )

    def test_backend_startup_gets_a_fresh_deadline_after_confirmation(self):
        start = self.source.index("fn start_backend_blocking(")
        end = self.source.index("fn start_backend_blocking_with_options(", start)
        block = self.source[start:end]

        benchmark_session_at = block.index(
            "Instant::now() + FIRST_START_SESSION_BUDGET"
        )
        benchmark_work_at = block.index("let first_start_work_deadline =")
        benchmark_at = block.index(
            "ensure_windows_linux_first_start_benchmark("
        )
        backend_session_at = block.index(
            "let backend_session_deadline = Instant::now() + NORMAL_BACKEND_STARTUP_TIMEOUT;"
        )
        backend_work_at = block.index("let backend_work_deadline =")
        backend_at = block.index(
            "start_backend_blocking_with_options_until("
        )

        self.assertLess(benchmark_session_at, benchmark_work_at)
        self.assertLess(benchmark_work_at, benchmark_at)
        self.assertLess(benchmark_at, backend_session_at)
        self.assertLess(backend_session_at, backend_work_at)
        self.assertLess(backend_work_at, backend_at)
        self.assertIn("first_start_work_deadline,", block)
        self.assertIn("first_start_session_deadline,", block)
        self.assertIn("backend_work_deadline,", block)
        self.assertIn("backend_session_deadline,", block)

    def test_start_now_cancellation_bypasses_result_confirmation(self):
        self.assertIn(
            "if publish_first_start_ui && !cancelled",
            self.first_start,
        )
        self.assertIn("control.cancel_requested", self.first_start)

    def test_all_normal_startup_retries_share_one_absolute_deadline(self):
        start = self.source.index(
            "fn start_backend_blocking_with_options_internal("
        )
        end = self.source.index(
            "\nfn start_backend_blocking_with_options_once(", start
        )
        internal = self.source[start:end]

        self.assertIn("startup_deadline: Instant", internal)
        self.assertNotIn("Instant::now() + startup_timeout", internal)
        self.assertIn("if Instant::now() >= startup_deadline", internal)
        self.assertIn("startup_deadline,", internal)

        options_start = self.source.index(
            "fn start_backend_blocking_with_options("
        )
        options_end = self.source.index(
            "// Only the manual benchmark lifecycle", options_start
        )
        options_block = self.source[options_start:options_end]
        self.assertIn(
            "let startup_deadline = Instant::now() + startup_timeout;",
            options_block,
        )

        restore_start = self.source.index(
            "fn start_backend_blocking_with_options_for_benchmark_restore("
        )
        restore_end = self.source.index(
            "fn start_backend_blocking_with_options_until(", restore_start
        )
        restore_block = self.source[restore_start:restore_end]
        self.assertIn(
            "let startup_deadline = Instant::now() + startup_timeout;",
            restore_block,
        )

        until_start = self.source.index(
            "fn start_backend_blocking_with_options_until("
        )
        until_end = self.source.index(
            "fn start_backend_blocking_with_options_internal(", until_start
        )
        until_block = self.source[until_start:until_end]
        self.assertIn("startup_deadline: Instant", until_block)
        self.assertIn("startup_deadline,", until_block)

        once_start = self.source.index(
            "fn start_backend_blocking_with_options_once("
        )
        once_end = self.source.index("\nfn ", once_start + 4)
        once = self.source[once_start:once_end]

        call_start = internal.index(
            "let result = start_backend_blocking_with_options_once("
        )
        call_end = internal.index("\n        );", call_start)
        startup_call = internal[call_start:call_end]
        self.assertIn(
            "inference_device_override,\n            startup_deadline,\n            cleanup_deadline,",
            startup_call,
        )
        self.assertNotIn("startup_timeout", startup_call)

        self.assertIn("startup_deadline: Instant", once)
        self.assertNotIn("startup_timeout", once)
        self.assertIn("let deadline = startup_deadline;", once)
        self.assertIn(
            "if Instant::now() >= startup_deadline",
            once,
        )
        self.assertNotIn(
            "let deadline = Instant::now() + startup_timeout;",
            once,
        )

    def test_first_start_uses_owned_spawn_and_poll_not_output(self):
        self.assertIn("command.spawn()", self.first_start)
        self.assertIn("child.try_wait()", self.first_start)
        self.assertNotIn("command.output()", self.first_start)

    def test_progress_and_cancellation_paths_are_passed_to_python(self):
        self.assertIn('.env("RDT_BENCHMARK_PROGRESS_PATH", &progress_path)', self.first_start)
        self.assertIn('.env("RDT_BENCHMARK_CANCEL_PATH", &cancel_path)', self.first_start)
        self.assertIn('app.emit("rdt-first-start-progress"', self.first_start)

    def test_start_now_is_enabled_only_after_verified_cpu_readiness(self):
        self.assertIn("first_start_cpu_readiness_passed(&progress)", self.first_start)
        self.assertIn("control.cpu_ready = true", self.first_start)
        command_start = self.source.index("fn start_now_first_start(")
        command_end = self.source.index(
            "const NORMAL_BACKEND_STARTUP_TIMEOUT", command_start
        )
        command = self.source[command_start:command_end]
        self.assertIn("if !control.cpu_ready", command)
        self.assertIn("control.cancel_requested = true", command)
        self.assertIn(".create_new(true)", command)

    def test_first_start_waits_for_explicit_confirmation_before_server_start(self):
        self.assertIn("first_start_confirmation_summary(&report_path, model)", self.first_start)
        self.assertIn("while control.confirmation_pending", self.first_start)
        self.assertIn("&& !control.confirmation_accepted", self.first_start)
        self.assertIn("&& !state.shutdown_requested.load(Ordering::SeqCst)", self.first_start)
        self.assertIn("first_start_control_changed", self.first_start)
        self.assertIn('"phase": "benchmark-awaiting-confirmation"', self.source)
        self.assertIn("fn confirm_first_start(", self.source)
        self.assertIn("control.confirmation_accepted = true", self.source)
        start = self.source.index("fn start_backend_blocking(")
        end = self.source.index("fn start_backend_blocking_with_options(", start)
        startup = self.source[start:end]
        benchmark = startup.index("ensure_windows_linux_first_start_benchmark(")
        backend = startup.index("start_backend_blocking_with_options_until(")
        self.assertLess(benchmark, backend)

    def test_comparison_complete_requires_two_qualified_candidates(self):
        start = self.source.index("fn first_start_confirmation_summary(")
        end = self.source.index("fn ensure_windows_linux_first_start_benchmark(", start)
        summary = self.source[start:end]
        self.assertIn("let qualified_count = results", summary)
        self.assertIn("qualified_count >= 2", summary)
        self.assertNotIn("results.len() >= 2", summary)

    def test_first_start_confirmation_accepts_identity_bound_partial_profiles(self):
        start = self.source.index("fn first_start_confirmation_summary(")
        end = self.source.index("fn ensure_windows_linux_first_start_benchmark(", start)
        summary = self.source[start:end]
        self.assertIn('"partial_engine_profile"', summary)
        self.assertIn('"engine_profile"', summary)
        self.assertIn('"worker_sha256"', summary)
        self.assertIn('"identity_kind"', summary)
        self.assertIn('"identity_value"', summary)
        self.assertIn('"comparisonComplete"', summary)

    def test_stop_backend_releases_first_start_confirmation_waiter(self):
        start = self.source.index("fn stop_backend_blocking(")
        end = self.source.index("struct BrowserOption", start)
        stop = self.source[start:end]

        reset = stop.index("*control = FirstStartControl::default();")
        notify = stop.index("state.first_start_control_changed.notify_all();")
        self.assertLess(
            reset,
            notify,
            "Stop must reset the pending confirmation state before waking its waiter.",
        )
        self.assertIn("while control.confirmation_pending", self.first_start)
        self.assertIn("&& !control.confirmation_accepted", self.first_start)
        self.assertIn("&& !state.shutdown_requested.load(Ordering::SeqCst)", self.first_start)


    def test_app_shutdown_sets_gate_cancels_first_start_and_wakes_waiters(self):
        start = self.source.index("fn request_app_shutdown(")
        end = self.source.index("fn check_preferred_port(", start)
        helper = self.source[start:end]

        gate = helper.index("state.shutdown_requested.store(true, Ordering::SeqCst)")
        control_lock = helper.index(".first_start_control")
        mutex_lock = helper.index(".lock()", control_lock)
        self.assertLess(control_lock, mutex_lock)
        self.assertLess(gate, control_lock)
        self.assertIn("control.cancel_requested = true", helper)
        self.assertIn("control.cancel_path.as_ref()", helper)
        self.assertIn("create_new(true)", helper)
        self.assertIn(".truncate(true)", helper)
        self.assertLess(
            helper.index("metadata.file_type().is_file()"),
            helper.index(".truncate(true)"),
        )
        self.assertIn(r'write_all(b"shutdown\n")', helper)
        self.assertIn("marker.sync_all()", helper)
        self.assertIn("state.first_start_control_changed.notify_all()", helper)

    def test_app_shutdown_interrupts_confirmation_without_starting_server(self):
        wait_start = self.first_start.index("while control.confirmation_pending")
        wait_end = self.first_start.index(
            "if !control.confirmation_accepted", wait_start
        )
        wait = self.first_start[wait_start:wait_end]

        self.assertIn("state.shutdown_requested.load(Ordering::SeqCst)", wait)
        self.assertIn("*control = FirstStartControl::default()", wait)
        self.assertIn("notify_all()", wait)
        self.assertIn("The server was not started.", wait)

    def test_app_shutdown_stops_owned_benchmark_before_releasing_lifecycle(self):
        monitor_start = self.first_start.index(
            "let exit_result: Result<std::process::ExitStatus, String> = loop"
        )
        monitor_end = self.first_start.index(
            "let (cancelled, cpu_readiness_verified)", monitor_start
        )
        monitor = self.first_start[monitor_start:monitor_end]

        self.assertLess(
            monitor.index("state.shutdown_requested.load(Ordering::SeqCst)"),
            monitor.index("child.try_wait()"),
        )
        self.assertIn("FIRST_START_NATIVE_CLEANUP_RESERVE", self.first_start)
        self.assertIn("terminate_windows_job_until(", self.first_start)
        self.assertIn("terminate_process_group_until(", self.first_start)

        once_start = self.source.index(
            "fn start_backend_blocking_with_options_once("
        )
        once_end = self.source.index(
            "\n#[tauri::command]\nasync fn stop_backend", once_start
        )
        once = self.source[once_start:once_end]
        self.assertLess(
            once.index("let _lifecycle"),
            once.index("state.shutdown_requested.load(Ordering::SeqCst)"),
        )
        self.assertIn("backend startup was cancelled", once)

    def test_window_close_and_app_quit_share_serialized_shutdown(self):
        event_start = self.source.index("app.run(|handle, event| match event {")
        events = self.source[event_start:]
        close_start = events.index("tauri::RunEvent::WindowEvent")
        exit_start = events.index("tauri::RunEvent::ExitRequested")
        close = events[close_start:exit_start]

        self.assertIn("request_app_shutdown(&state)", close)
        self.assertLess(
            close.index("request_app_shutdown(&state)"),
            close.index("handle.exit(0)"),
        )

        exit_end = events.index("// Normal launch", exit_start)
        exit_handler = events[exit_start:exit_end]
        request = exit_handler.index("request_app_shutdown(&state)")
        wait = exit_handler.index(".lifecycle")
        cleanup = exit_handler.index("stop_owned_and_orphan_backends(&state)")
        self.assertLess(request, wait)
        self.assertLess(wait, cleanup)
        self.assertIn(
            "state.shutdown_requested.store(false, Ordering::SeqCst)",
            exit_handler,
        )
        self.assertIn("api.prevent_exit()", exit_handler)

    def test_stop_routes_cleanup_pending_group_through_owned_stop(self):
        predicate_start = self.source.index(
            "fn has_managed_process(&self) -> bool"
        )
        predicate_end = self.source.index("\n    fn status(&self)", predicate_start)
        predicate = self.source[predicate_start:predicate_end]
        self.assertIn("inner.child.is_some()", predicate)
        self.assertIn("inner.process_group.is_some()", predicate)
        self.assertIn("inner.windows_job.is_some()", predicate)

        stop_start = self.source.index("fn stop_owned_and_orphan_backends(")
        stop_end = self.source.index("\\n}", stop_start) + 2
        stop_body = self.source[stop_start:stop_end]
        owned_check = stop_body.index(
            "status.running || state.has_managed_process()"
        )
        owned_stop = stop_body.index("state.stop()?", owned_check)
        other_manager = stop_body.index(
            "else if other_manager_instance_exists()", owned_check
        )
        self.assertLess(owned_check, owned_stop)
        self.assertLess(owned_stop, other_manager)

        backend_stop_start = self.source.index("fn stop(&self) -> Result<BackendStatus, String>")
        backend_stop_end = self.source.index("\n    }", backend_stop_start) + 6
        backend_stop = self.source[backend_stop_start:backend_stop_end]
        self.assertIn("if let Some(group) = process_group", backend_stop)
        self.assertIn(
            "terminate_process_group(group, child.as_mut())",
            backend_stop,
        )
        self.assertIn("inner.windows_job = windows_job", backend_stop)
        self.assertIn("terminate_windows_job_until(", backend_stop)
        self.assertIn("inner.managed_lock = managed_lock", backend_stop)

    def test_unconfirmed_cleanup_retains_group_and_manager_lock(self):
        self.assertIn("startup_process_cleanup_unconfirmed", self.source)
        self.assertIn("inner.process_group = Some(process_group)", self.source)
        self.assertIn("inner.managed_lock = manager_lock.take()", self.source)
        self.assertIn(
            "error.contains(FIRST_START_CLEANUP_UNCONFIRMED_MARKER)",
            self.source,
        )
        self.assertIn(
            "return Err(error);",
            self.source[self.source.index(
                "error.contains(FIRST_START_CLEANUP_UNCONFIRMED_MARKER)"
            ):],
        )

    def test_backend_readiness_cannot_complete_after_work_deadline(self):
        start = self.source.index(
            "fn start_backend_blocking_with_options_once("
        )
        end = self.source.index("\nfn ", start + 4)
        once = self.source[start:end]
        ready = once.index("if backend_ready")
        deadline = once.index("if Instant::now() >= deadline", ready)
        assignment = once.index("is_ready = true", ready)
        self.assertLess(deadline, assignment)
        self.assertIn("cleanup_startup_child(&mut child", once)

    def test_first_start_never_uses_unbounded_child_wait(self):
        self.assertNotIn("child.wait()", self.first_start)
        self.assertIn("child.try_wait()", self.first_start)
        self.assertIn("cleanup_deadline", self.first_start)

    def test_cleanup_closure_is_released_before_manager_lock_transfer(self):
        start = self.source.index(
            "fn start_backend_blocking_with_options_once("
        )
        end = self.source.index("fn stop_backend(", start + 4)
        once = self.source[start:end]
        closure_release = once.index("drop(cleanup_startup_child);")
        lock_transfers = []
        needle = "inner.managed_lock = manager_lock.take();"
        offset = 0
        while True:
            found = once.find(needle, offset)
            if found < 0:
                break
            lock_transfers.append(found)
            offset = found + len(needle)

        self.assertEqual(
            len(lock_transfers),
            2,
            "Expected one ownership transfer in the cleanup-failure closure "
            "and one in the successful startup path.",
        )
        self.assertLess(
            lock_transfers[0],
            closure_release,
            "Cleanup failure must retain the manager lock before the closure is dropped.",
        )
        self.assertLess(
            closure_release,
            lock_transfers[1],
            "Successful startup must transfer the manager lock after dropping the closure.",
        )

    def test_report_profile_and_checkpoint_are_not_deleted_on_cancel(self):
        self.assertIn("run marker and scheduler checkpoint for resume", self.first_start)
        self.assertNotIn("remove_file(&report_path)", self.first_start)
        self.assertNotIn("remove_file(&profile_path)", self.first_start)

    def test_unconfirmed_backend_cleanup_keeps_start_reservation_until_stop(self):
        start = self.source.index("fn start_backend_blocking(")
        end = self.source.index(chr(10) + "fn start_backend_blocking_with_options(", start)
        block = self.source[start:end]

        guard = block.index("let cleanup_unconfirmed = match &result")
        marker_check = block.index(
            "error.contains(FIRST_START_CLEANUP_UNCONFIRMED_MARKER)",
            guard,
        )
        early_return = block.index("return result;", marker_check)
        reservation_reset = block.index(
            "*control = FirstStartControl::default();",
            early_return,
        )

        self.assertLess(guard, marker_check)
        self.assertLess(marker_check, early_return)
        self.assertLess(early_return, reservation_reset)

        stop_start = self.source.index("fn stop_backend_blocking(")
        stop_end = self.source.index(chr(10) + "fn ", stop_start + 4)
        stop_block = self.source[stop_start:stop_end]
        self.assertLess(
            stop_block.index("result?;"),
            stop_block.index("*control = FirstStartControl::default();"),
        )

    def test_reservation_remains_until_normal_backend_start_returns(self):
        start = self.source.index("fn start_backend_blocking(")
        end = self.source.index("\nfn start_backend_blocking_with_options(", start)
        block = self.source[start:end]

        backend_start = block.index(
            "let result = start_backend_blocking_with_options_until("
        )
        cleanup_check = block.index(
            "let cleanup_unconfirmed = match &result", backend_start
        )
        reservation_release = block.index(
            "*control = FirstStartControl::default()", cleanup_check
        )

        self.assertLess(backend_start, cleanup_check)
        self.assertLess(cleanup_check, reservation_release)
        self.assertIn("if cleanup_unconfirmed {", block)
        self.assertIn("while control.confirmation_pending", self.first_start)
        self.assertIn("&& !control.confirmation_accepted", self.first_start)
        self.assertIn("&& !state.shutdown_requested.load(Ordering::SeqCst)", self.first_start)
        self.assertIn("first_start_control_changed", self.source)
        self.assertIn("control.confirmation_accepted = true", self.source)


    def test_child_logs_do_not_use_unread_pipes(self):
        self.assertIn(".stdout(Stdio::from(stdout_log))", self.first_start)
        self.assertIn(".stderr(Stdio::from(log))", self.first_start)
        self.assertNotIn(".stdout(Stdio::piped())", self.first_start)
        self.assertNotIn(".stderr(Stdio::piped())", self.first_start)

    def test_progress_payload_excludes_device_identity_and_worker_paths(self):
        helper_start = self.source.index("fn first_start_progress_event(")
        helper_end = self.source.index(
            "fn first_start_confirmation_summary(", helper_start
        )
        helper = self.source[helper_start:helper_end]
        self.assertIn('"benchmarkable_count"', helper)
        self.assertIn('"pending_count"', helper)
        self.assertNotIn('"identity_value"', helper)
        self.assertNotIn('"worker_path"', helper)

    def test_process_tree_is_stopped_before_backend_handoff(self):
        self.assertIn("terminate_process_group_until(", self.first_start)
        self.assertIn("cleanup_deadline", self.first_start)
        self.assertIn("if !stopped || !matches!(child.try_wait(), Ok(Some(_)))", self.first_start)
        self.assertIn("inner.process_group = Some(child_pid)", self.first_start)
        self.assertNotIn("child.wait()", self.first_start)
        terminate = self.first_start.index("terminate_process_group_until(")
        retain = self.first_start.index("inner.process_group = Some(child_pid)", terminate)
        self.assertLess(terminate, retain)


    def test_native_watchdog_uses_work_deadline_and_leaves_cleanup_window(self):
        self.assertIn("let monitor_deadline = work_deadline;", self.first_start)
        self.assertIn("FIRST_START_NATIVE_CLEANUP_RESERVE", self.source)
        self.assertIn("cleanup_deadline", self.first_start)
        self.assertNotIn("let monitor_deadline = session_deadline;", self.first_start)
        self.assertIn(
            "if std::time::Instant::now() >= monitor_deadline",
            self.first_start,
        )
        self.assertNotIn("180-second Start Server session budget", self.first_start)


    def test_windows_cleanup_commands_and_snapshots_are_bounded(self):
        self.assertIn("struct WindowsCommandCapture", self.source)
        self.assertIn("fn create_windows_command_capture_file(", self.source)
        self.assertIn("fn read_windows_command_capture(", self.source)
        self.assertIn("WINDOWS_COMMAND_CAPTURE_MAX_BYTES", self.source)

        start = self.source.index("fn run_windows_command_until(")
        end = self.source.index(chr(10) + "#[cfg(windows)]", start)
        helper = self.source[start:end]

        self.assertIn(".spawn()", helper)
        self.assertIn("child.try_wait()", helper)
        self.assertIn("windows_command_capture_limit_violation(&capture)", helper)
        self.assertIn("terminate_windows_command_until(", helper)

        loop_start = helper.index("let status = loop")
        live_limit_check = helper.index(
            "windows_command_capture_limit_violation(&capture)", loop_start
        )
        child_poll = helper.index("match child.try_wait()", loop_start)
        self.assertLess(live_limit_check, child_poll)

        termination_start = self.source.index("fn terminate_windows_command_until(")
        termination_end = self.source.index(
            chr(10) + "#[cfg(windows)]", termination_start
        )
        termination = self.source[termination_start:termination_end]
        self.assertIn("child.kill()", termination)
        self.assertIn("child.try_wait()", termination)
        self.assertIn("KILL_REAP_GRACE", termination)
        self.assertNotIn("child.wait()", termination)
        self.assertIn(".stdout(Stdio::from(stdout_file))", helper)
        self.assertIn(".stderr(Stdio::from(stderr_file))", helper)
        self.assertNotIn("Stdio::piped()", helper)
        self.assertNotIn("std::thread::spawn", helper)
        self.assertNotIn("read_to_end", helper)
        self.assertNotIn("child.wait()", helper)

        capture = self.source[
            self.source.index("struct WindowsCommandCapture"):
            self.source.index("fn run_windows_command_until(")
        ]
        self.assertIn("impl Drop for WindowsCommandCapture", capture)
        self.assertIn("fs::remove_file", capture)
        self.assertIn("create_new(true)", capture)


    def test_windows_first_start_is_suspended_and_job_owned(self):
        spawn = self.first_start.index("command.spawn()")
        assign = self.first_start.index("assign_windows_child_to_job(&child, &windows_job)")
        resume = self.first_start.index("resume_windows_suspended_child(&child)")
        self.assertLess(spawn, assign)
        self.assertLess(assign, resume)
        self.assertIn("WINDOWS_CREATE_NO_WINDOW | WINDOWS_CREATE_SUSPENDED", self.first_start)
        self.assertIn("let windows_job = match create_windows_job()", self.first_start)
        self.assertIn("skipping the first-start benchmark", self.first_start)
        self.assertIn("using capability-aware fallback", self.first_start)
        self.assertNotIn("let windows_job = create_windows_job()?;", self.first_start)
        self.assertIn("JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE", self.source)
        self.assertIn("OpenProcess(", self.source)
        self.assertIn("AssignProcessToJobObject(", self.source)
        self.assertIn("QueryInformationJobObject(", self.source)
        self.assertIn("TerminateJobObject(", self.source)

        retain_start = self.source.index("fn retain_first_start_windows_process(")
        retain_end = self.source.index("fn send_signal_checked(", retain_start)
        retain = self.source[retain_start:retain_end]
        self.assertIn("inner.child = Some(child)", retain)
        self.assertIn("inner.windows_job = job", retain)


    def test_windows_job_creation_failure_skips_benchmark_without_launching_a_child(self):
        create = self.first_start.index("let windows_job = match create_windows_job()")
        spawn = self.first_start.index("command.spawn()", create)
        failure = self.first_start.index("Err(error) =>", create)
        fallback = self.first_start.index("return Ok(())", failure)
        self.assertLess(create, failure)
        self.assertLess(failure, fallback)
        self.assertLess(fallback, spawn)
        self.assertIn("skipping the first-start benchmark", self.first_start)
        self.assertIn("using capability-aware fallback", self.first_start)


    def test_windows_stop_keeps_legacy_descendant_cleanup_for_non_job_backends(self):
        stop_start = self.source.index(
            "fn stop(&self) -> Result<BackendStatus, String>"
        )
        stop_end = self.source.index("\n}\n\n#[cfg(unix)]", stop_start)
        stop = self.source[stop_start:stop_end]
        job_branch = stop.index("if let Some(job) = windows_job.as_ref()")
        group_branch = stop.index("else if let Some(group) = process_group", job_branch)
        child_branch = stop.index("else if let Some(child) = child.as_mut()", group_branch)
        self.assertLess(job_branch, group_branch)
        self.assertLess(group_branch, child_branch)
        self.assertIn(
            "terminate_process_group(group, child.as_mut())",
            stop[group_branch:child_branch],
        )

        retain_start = self.source.index("fn retain_first_start_windows_process(")
        retain_end = self.source.index(
            "fn send_signal_checked(", retain_start
        )
        retain = self.source[retain_start:retain_end]
        self.assertIn(
            "let process_group = job.as_ref().map(|_| child_pid);",
            retain,
        )
        self.assertIn("inner.process_group = process_group;", retain)

    def test_app_shutdown_interrupts_normal_backend_startup_before_registration(self):
        start = self.source.index("fn start_backend_blocking_with_options_once(")
        end = self.source.index(chr(10) + "fn ", start + 1)
        startup = self.source[start:end]

        shutdown_check = "if state.shutdown_requested.load(Ordering::SeqCst)"
        spawn = startup.index("let mut child = command")
        pre_spawn_gate = startup.rindex(shutdown_check, 0, spawn)
        self.assertLess(pre_spawn_gate, spawn)

        readiness_loop = startup.index("while Instant::now() < deadline")
        readiness_poll = startup.index("match child.try_wait()", readiness_loop)
        loop_gate = startup.index(shutdown_check, readiness_loop)
        self.assertLess(loop_gate, readiness_poll)
        self.assertIn("cleanup_startup_child(", startup[loop_gate:readiness_poll])

        registration = startup.index("inner.child = Some(child)")
        registration_gate = startup.rindex(shutdown_check, 0, registration)
        self.assertGreater(registration_gate, readiness_poll)
        self.assertIn(
            "cleanup_startup_child(",
            startup[registration_gate:registration],
        )



if __name__ == "__main__":
    unittest.main()
