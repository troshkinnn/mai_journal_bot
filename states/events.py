from aiogram.fsm.state import State, StatesGroup


class AddEvent(StatesGroup):
    choosing_subject = State()
    choosing_type = State()
    entering_title = State()
    entering_date = State()
