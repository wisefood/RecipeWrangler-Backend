from recipe_wrangler.services.adaptation import inline_stages as st
from recipe_wrangler.services.adaptation.wording import readable


class Client:
    def __init__(self, reply):
        self.reply, self.case = reply, None

    def __call__(self, messages, schema_name, max_tokens):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def row(**over):
    return dict({'recipe_id': 'inline:x', 'status': 'adapted', 'original': {'title': 'T', 'lines': ['8 sausages'], 'steps': ['Fry the sausages.']},
                 'adapted': {'title': 'T', 'lines': ['use Sausages, pork, reduced fat, raw'], 'steps': ['Fry the sausages.']},
                 'swap': [{'candidate_label': 'Sausages, pork, reduced fat, raw'}], 'benefit': {'notes': []}, 'provenance': {}}, **over)


def test_swapped_food_is_said_plainly_and_the_recipe_is_left_alone():
    out = readable(row())
    assert out['adapted']['lines'] == ['use reduced-fat pork sausages']
    assert out['original'] == row()['original']
    assert out['swap'] == row()['swap']


def test_model_step_check_rewrites_the_steps():
    reply = '{"steps_fit": false, "problems": ["x"], "steps": ["Fry gently."], "notes": []}'
    assert st.with_reviewed_steps(row(), Client(reply))['adapted']['steps'] == ['Fry gently.']


def test_model_failure_keeps_the_code_written_answer():
    assert st.with_reviewed_steps(row(), Client(RuntimeError('down'))) == row()


def test_additions_are_not_sent_to_the_model():
    added = row(swap=[{'addition': 'peas'}])
    assert st.with_reviewed_steps(added, Client(AssertionError('called'))) == added
