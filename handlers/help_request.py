from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from db.models import HelpRequest
from db.queries import get_user_groups
from kbds.inline_kbds import back_to_main_kbds

help_router = Router()


class AskHelp(StatesGroup):
    entering_question = State()


@help_router.callback_query(F.data == "menu:help_request")
async def start_help_request(callback: CallbackQuery, state: FSMContext):
    await callback.message.edit_text("Опиши, с чем нужна помощь — увидят все в группе:")
    await state.set_state(AskHelp.entering_question)
    await callback.answer()


@help_router.message(AskHelp.entering_question)
async def save_help_request(message: Message, state: FSMContext, session):
    memberships = await get_user_groups(session, message.from_user.id)
    if not memberships:
        await message.answer("Ты не привязан к группе.")
        await state.clear()
        return

    request = HelpRequest(
        group_id=memberships[0].group_id,
        author_id=message.from_user.id,
        question=message.text,
    )
    session.add(request)
    await session.commit()

    await message.answer("✅ Запрос опубликован. Кто разберётся — откликнется в чате.", reply_markup=back_to_main_kbds())
    await state.clear()


# Заглушка на будущее: список открытых запросов помощи по группе
async def get_open_help_requests(session, group_id: int) -> list[HelpRequest]:
    result = await session.execute(
        select(HelpRequest).where(HelpRequest.group_id == group_id, HelpRequest.status == "open")
    )
    return result.scalars().all()
