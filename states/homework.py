from aiogram.fsm.state import State, StatesGroup


class AddHomework(StatesGroup):
    choosing_subject = State()
    entering_text = State()
    entering_deadline = State()
