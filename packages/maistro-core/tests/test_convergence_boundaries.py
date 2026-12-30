import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from maistro.container import Container
from maistro.runs.model import AttemptResult, AttemptStatus, RunStatus


class ChatBoundaryTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.run_record = SimpleNamespace(run_id="turn", workspace_id="workspace")
        self.owner = Mock(spec=Container)
        self.owner.working_memory = Mock()
        self.owner.chat_admitter = Mock()
        self.owner.conduit = SimpleNamespace(route_request=AsyncMock(return_value={}))
        self.owner._admit_chat_turn = AsyncMock(return_value=self.run_record)
        self.owner._terminalize = AsyncMock()
        self.owner._sweep_chat_runs = AsyncMock()
        self.owner._execute_chat_turn = AsyncMock()
        self.owner._close_chat_run = Container._close_chat_run.__get__(self.owner)
        self.owner._release_chat_dispatch = Container._release_chat_dispatch.__get__(self.owner)
        self.owner._prepare_chat_dispatch = Container._prepare_chat_dispatch.__get__(self.owner)
        self.owner._chat_memory_agent_id = AsyncMock(return_value="agent-1")

    async def test_context_is_prepared_once_before_dispatch(self) -> None:
        messages = [{"role": "user", "content": "hello"}]
        block = {"role": "system", "content": "context"}

        async def execute(run, original, dispatch):
            self.assertIs(run, self.run_record)
            self.assertIs(original, messages)
            return await dispatch()

        self.owner._execute_chat_turn.side_effect = execute
        with (
            patch(
                "maistro.container.working_memory_context_message",
                new_callable=AsyncMock,
                return_value=block,
            ) as read,
            patch("maistro.container.chat_turn_outcome", return_value={}),
        ):
            result = await Container.route_request(self.owner, messages)
        read.assert_awaited_once_with(
            self.owner.working_memory, "workspace", messages, agent_id="agent-1"
        )
        self.owner._chat_memory_agent_id.assert_awaited_once()
        send = self.owner.conduit.route_request
        send.assert_awaited_once()
        self.assertEqual(send.await_args.kwargs["context_messages"], (block,))
        self.assertEqual(send.await_args.kwargs["turn_id"], "turn")
        self.assertEqual(result["run_id"], "turn")
        self.owner._terminalize.assert_awaited_once_with("turn", RunStatus.COMPLETED, {}, None)

    async def test_disconnect_during_context(self) -> None:
        started = asyncio.Event()

        async def block(*args: object, **kwargs: object) -> None:
            started.set()
            await asyncio.Event().wait()

        with patch("maistro.container.working_memory_context_message", block):
            task = asyncio.create_task(Container.route_request(self.owner, []))
            await asyncio.wait_for(started.wait(), timeout=2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.owner.chat_admitter.release_dispatch_pending.assert_called_once_with("turn")
        self.owner._terminalize.assert_awaited_once_with("turn", RunStatus.CANCELLED, None, None)
        self.owner._execute_chat_turn.assert_not_awaited()

    async def test_adopted_run_context_failure(self) -> None:
        with (
            patch("maistro.container.working_memory_context_message", side_effect=ValueError("x")),
            self.assertRaises(ValueError),
        ):
            await Container.route_request(self.owner, [], run=self.run_record)
        self.owner._admit_chat_turn.assert_not_awaited()
        self.owner.chat_admitter.release_dispatch_pending.assert_called_once_with("turn")
        self.assertEqual(self.owner._terminalize.await_args.args[1], RunStatus.FAILED)
        self.owner._execute_chat_turn.assert_not_awaited()


class EvidenceTests(TestCase):
    def test_in_place_union_cannot_rewrite_nested_evidence(self) -> None:
        record = AttemptResult(
            attempt_id="a",
            node_run_id="n",
            ordinal=1,
            status=AttemptStatus.COMPLETED,
            result={"payload": {"approved": False}},
            finished_at=datetime.now(UTC),
        )
        before = record.model_dump_json()
        payload = record.result["payload"]
        with self.assertRaises(TypeError):
            payload |= {"approved": True}
        self.assertEqual(record.model_dump_json(), before)
