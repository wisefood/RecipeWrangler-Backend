"""A model that wants a step gone must not leave its comment as a cooking step."""
import pytest

from recipe_wrangler.services.adaptation.step_review import ReviewOut, problems_with

STEPS = ['Fry the meat', 'Boil the potatoes in their skins until tender']
ROW = {'original': {'steps': STEPS}, 'adapted': {'steps': STEPS, 'lines': ['675 g pork']}}


@pytest.mark.parametrize('comment', [
    'Remove the steps about potatoes as they are not in the ingredients', 'Remove this step as potatoes are not in the ingredient list',
    'This step should be removed as potatoes are not in the ingredient list'])
def test_a_comment_is_not_a_step(comment):
    assert problems_with(ReviewOut(steps_fit=False, steps=[STEPS[0], comment]), ROW)


def test_cooking_text_with_the_same_verbs_passes():
    assert not problems_with(ReviewOut(steps_fit=False, steps=['Remove the pork from the pan', STEPS[1]]), ROW)
