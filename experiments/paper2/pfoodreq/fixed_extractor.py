"""Evaluation-only variant of the production constraint extractor.

Five general changes; production code is not modified:

1. JSON-schema structured output (gpt-oss often fails tool calling).
2. Numeric and worded nutrient limits are a schema field.
3. Ingredient names are copied as written, not shortened, split or reworded.
4. title_keywords only for words the title itself must contain.
5. The kind of recipe asked for has its own field, so it is not read as an
   ingredient or title word. The evaluation does not search on that field (the
   benchmark tag is applied separately); production would have to.
"""

from __future__ import annotations

from typing import Literal

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from recipe_wrangler.tools.recipe_search_constraints import (
    EXTRACT_CONSTRAINTS_HUMAN_PROMPT,
    EXTRACT_CONSTRAINTS_SYSTEM_PROMPT,
    ExtractConstraintsOutput,
    RecipeConstraintExtractor,
)


class NutrientLimit(BaseModel):
    nutrient: Literal[
        "calories", "protein", "carbohydrates", "fat", "saturated fat", "sugar", "other"
    ] = Field(
        description=(
            "The thing being limited. When the limit is a share of calories, "
            "this is the nutrient supplying that share, not 'calories'."
        )
    )
    level: Literal["low", "medium", "high"] | None = Field(
        None, description="Set when a word is used instead of numbers."
    )
    min: float | None = None
    max: float | None = None
    percent_of_calories: bool = Field(
        False, description="True when the numbers are a share of calories."
    )


class FixedOutput(ExtractConstraintsOutput):
    title_query: str | None = None
    recipe_category: list[str] = Field(
        default_factory=list,
        description=(
            "Words naming the kind of recipes wanted, as in '<kind> recipes' or "
            "'<kind> dishes', whether the kind is a food, region, occasion, "
            "method, or equipment."
        ),
    )
    preferred_ingredients: list[str] = Field(
        default_factory=list,
        description="Ingredients the user says the recipe has, copied as written.",
    )
    nutrient_limits: list[NutrientLimit] = Field(default_factory=list)
    nutrition_claims: list[str] = Field(
        default_factory=list,
        description="Leave empty. Nutrient requirements go into nutrient_limits.",
    )


OLD_INGREDIENT_RULE = """- Put requested ingredients into preferred_ingredients. Use the singular
  canonical ingredient name whenever grammatically valid (for example,
  "eggs" becomes "egg" and "tomatoes" becomes "tomato").
"""
NEW_INGREDIENT_RULE = """- Put requested ingredients into preferred_ingredients.
- Copy each ingredient name, requested or excluded, exactly as the user wrote
  it, plural or singular, keeping every word that describes it (form,
  preparation, fat or salt content). Never split one ingredient into several,
  even when its name contains "and", and never shorten it or replace it with a
  broader food.
"""
EXTRA_RULES = """- When the user asks for a kind of recipes or dishes, put the word or words
  naming that kind into recipe_category. This holds even when the word is also a
  food. Do not repeat it in preferred_ingredients, title_keywords, or
  title_query unless the user separately says the recipe has it or names one
  specific dish.
- title_keywords is only for words the user says the recipe's title must
  contain. Words describing the kind, category, occasion, region, or style of
  recipes wanted are not title keywords.
- Put every stated requirement on the amount of a nutrient or of energy into
  nutrient_limits, whether given as numbers, a range, a share of calories, or a
  word such as low or high. Never put them into nutrition_claims; this replaces
  the earlier rule about nutritional properties. A nutrient with an amount or
  limit attached is never a requested or excluded ingredient, even when its name
  is also a food and the user says the recipe should contain or have that amount. For a share of calories coming from
  a nutrient, the limited nutrient is that nutrient, not calories.

Question:
{question}
"""


def human_prompt() -> str:
    prompt = EXTRACT_CONSTRAINTS_HUMAN_PROMPT
    for old, new in (
        (OLD_INGREDIENT_RULE, NEW_INGREDIENT_RULE),
        ("\nQuestion:\n{question}\n", EXTRA_RULES),
    ):
        # Fail loudly if the production prompt changes under us.
        assert old in prompt, f"production prompt changed, missing: {old[:60]!r}"
        prompt = prompt.replace(old, new)
    return prompt


def fixed_extractor(**kwargs) -> RecipeConstraintExtractor:
    extractor = RecipeConstraintExtractor(**kwargs)
    prompt = ChatPromptTemplate.from_messages(
        [("system", EXTRACT_CONSTRAINTS_SYSTEM_PROMPT), ("human", human_prompt())]
    )

    def bind(llm) -> None:
        extractor.llm = llm
        extractor._build_chains()
        extractor.extract_constraints_chain = prompt | llm.with_structured_output(
            FixedOutput, method="json_schema"
        )

    extractor.bind = bind
    bind(extractor.llm)
    return extractor
