from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from common.access import is_group_representative
from common.texts import get_text
from db.queries import add_material, get_materials, get_subjects, get_user_groups
from kbds.inline_kbds import back_to_main_kbds, subjects_list_kbds
from states.materials import AddMaterial

materials_router = Router()


@materials_router.callback_query(F.data == "menu:materials")
async def choose_subject_for_materials(callback: CallbackQuery, session):
    memberships = await get_user_groups(session, callback.from_user.id)
    if not memberships:
        await callback.answer(get_text("no_group"), show_alert=True)
        return

    subjects = await get_subjects(session, memberships[0].group_id)
    await callback.message.edit_text(
        "По какому предмету показать материалы?",
        reply_markup=subjects_list_kbds(subjects, prefix="materials_subject"),
    )
    await callback.answer()


@materials_router.callback_query(F.data.startswith("materials_subject:"))
async def show_materials(callback: CallbackQuery, session):
    subject_id = int(callback.data.split(":")[1])
    materials = await get_materials(session, subject_id)

    if not materials:
        text = get_text("materials_empty")
    else:
        lines = [get_text("materials_list_title")]
        for m in materials:
            link = m.url or "📎 файл"
            lines.append(f"• {m.title} — {link}")
        text = "\n".join(lines)

    await callback.message.edit_text(text, reply_markup=back_to_main_kbds())
    await callback.answer()


@materials_router.callback_query(F.data == "add:material")
async def start_add_material(callback: CallbackQuery, session, state: FSMContext):
    memberships = await get_user_groups(session, callback.from_user.id)
    if not memberships:
        await callback.answer(get_text("no_group"), show_alert=True)
        return

    group_id = memberships[0].group_id
    if not await is_group_representative(session, callback.from_user.id, group_id):
        await callback.answer(get_text("access_denied_representative"), show_alert=True)
        return

    subjects = await get_subjects(session, group_id)
    await state.update_data(group_id=group_id)
    await callback.message.edit_text(
        "Выбери предмет:", reply_markup=subjects_list_kbds(subjects, prefix="material_subject")
    )
    await state.set_state(AddMaterial.choosing_subject)
    await callback.answer()


@materials_router.callback_query(AddMaterial.choosing_subject, F.data.startswith("material_subject:"))
async def choose_material_subject(callback: CallbackQuery, state: FSMContext):
    subject_id = int(callback.data.split(":")[1])
    await state.update_data(subject_id=subject_id)
    await callback.message.edit_text("Название материала (напр. «Лекция 3 — Матанализ»):")
    await state.set_state(AddMaterial.entering_title)
    await callback.answer()


@materials_router.message(AddMaterial.entering_title)
async def enter_material_title(message: Message, state: FSMContext):
    await state.update_data(title=message.text)
    await message.answer("Пришли ссылку на материал или сам файл:")
    await state.set_state(AddMaterial.entering_content)


@materials_router.message(AddMaterial.entering_content)
async def enter_material_content(message: Message, state: FSMContext, session):
    data = await state.get_data()
    file_id = None
    url = None

    if message.document:
        file_id = message.document.file_id
    elif message.text:
        url = message.text.strip()

    await add_material(
        session,
        group_id=data["group_id"],
        subject_id=data["subject_id"],
        title=data["title"],
        created_by=message.from_user.id,
        file_id=file_id,
        url=url,
    )
    await message.answer("✅ Материал добавлен.")
    await state.clear()
