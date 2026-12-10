"""Versioned evaluation behavior; source rule descriptions and weights come only from Excel.

Description fingerprints prevent applying reviewed checks to a different rule meaning.
These internal specifications are application code, not a second rules input.
"""

CATALOGUE_VERSION = "2026.12.1"

RULE_SPECS = {
    "R1": {
        "description_sha256": "a5f5f292c6e9da8c2f3bbc42c0222a68a9e36e3f1f035b4ad8993aa489b4d4ec",
        "scope": "individual",
        "applicability": "Every nonblank requirement.",
        "pass_criteria": "A complete structured subject, finite verb and object/complement express an "
        "obligation.",
        "fail_criteria": "A fragment or structurally incomplete statement lacks these essential components.",
        "exceptions": "Intransitive verbs may use an appropriate complement rather than a direct object.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R2": {
        "description_sha256": "9c26e19113a5141f56b9c8ee3818d2fc038c7cc9eaa49bc6d83d37f6c62cadf4",
        "scope": "individual",
        "applicability": "Every requirement's main obligation.",
        "pass_criteria": "The responsible entity is the grammatical subject and performs the main action in "
        "active voice.",
        "fail_criteria": "The main obligation is passive or its responsible actor is unidentified.",
        "exceptions": "A passive subordinate clause does not by itself violate the main-clause rule.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R3": {
        "description_sha256": "f6947dc3d1e4af65756f47910e0d1b7db84c95a43d1ff20217774832b5920f38",
        "scope": "individual",
        "applicability": "Every requirement with an identified entity.",
        "pass_criteria": "The subject and verb sensibly describe the responsible entity's role and "
        "capability.",
        "fail_criteria": "The action is assigned to an inappropriate entity or subject/verb meaning is "
        "inconsistent.",
        "exceptions": "Do not invent allowed entities or capabilities absent from context; use UNKNOWN when "
        "project knowledge is essential.",
        "required_context": ["allowed_entities"],
        "method": "model",
        "version": "2026.12.1",
    },
    "R4": {
        "description_sha256": "ec3b71008a36e19af51994007ecc8afc17920b67008c5a74560008e371a5e81b",
        "scope": "contextual",
        "applicability": "A domain-specific term needs a project definition.",
        "pass_criteria": "The supplied glossary/data dictionary defines the terms used.",
        "fail_criteria": "A complete supplied glossary demonstrably omits a term that requires definition or "
        "contradicts its use.",
        "exceptions": "Ordinary words do not need glossary entries; absent or incomplete glossary evidence "
        "yields UNKNOWN for unresolved terms.",
        "required_context": ["glossary"],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R5": {
        "description_sha256": "ec2aad1f10195847d74a73e1c35ee7d3047e0607eabc264d6c7de85448edb884",
        "scope": "individual",
        "applicability": "An article identifies the requirement's responsible entity.",
        "pass_criteria": "The identified entity uses definite 'the' rather than indefinite 'a' or 'an'.",
        "fail_criteria": "An indefinite article makes the responsible entity nonspecific.",
        "exceptions": "Indefinite articles inside examples, quantities, or subordinate objects are not "
        "automatically violations.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R6": {
        "description_sha256": "f6edcf077e9bab0c0b2e2027367b159a2d86261926f76941ab8791260f78bb2d",
        "scope": "individual",
        "applicability": "A physical or measurable quantity occurs.",
        "pass_criteria": "Each dimensional quantity has explicit appropriate units, including shared units "
        "in a range.",
        "fail_criteria": "A dimensional quantity omits units or uses units inappropriate for its quantity.",
        "exceptions": "Counts, IDs, versions, percentages and dimensionless ratios are legitimate "
        "exceptions; do not demand units on every digit.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R7": {
        "description_sha256": "11d851feb6574a6662eb6e27b3f63b6f00aed888c1296b24c50e6454261f5e59",
        "scope": "individual",
        "applicability": "A vague term is used to specify an obligation.",
        "pass_criteria": "Terms have bounded, objectively interpretable meanings.",
        "fail_criteria": "Unqualified vague terms leave the obligation indeterminate.",
        "exceptions": "Keyword hits are candidates: 'any' in a precise quantified condition or defined term "
        "may be acceptable.",
        "required_context": [],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R8": {
        "description_sha256": "1b31448824e44a6639a140680f1df032b7c33cc57a2260d524a9cfa4439cca50",
        "scope": "individual",
        "applicability": "Every requirement.",
        "pass_criteria": "No open discretion escape clause weakens the obligation.",
        "fail_criteria": "A phrase such as 'where possible' or 'as appropriate' leaves compliance optional "
        "without a defined condition.",
        "exceptions": "A precise explicit condition is not an escape clause.",
        "required_context": [],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R9": {
        "description_sha256": "c660fc5a7ca9b4b6290e96aceb26f1f6a9ee0958d8cafbcb52e553d38a97c060",
        "scope": "individual",
        "applicability": "Every requirement.",
        "pass_criteria": "The obligation's set/list is closed and explicit.",
        "fail_criteria": "An open-ended obligation uses 'including but not limited to', 'etc.' or 'and so "
        "on'.",
        "exceptions": "A quotation or external title containing these words is not automatically a live "
        "obligation.",
        "required_context": [],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R10": {
        "description_sha256": "7ec1cda93b89c1f112ef8602f9bc908124416772870079d451f34f7ccd81b716",
        "scope": "individual",
        "applicability": "Every requirement.",
        "pass_criteria": "The action is expressed directly without superfluous capability infinitives.",
        "fail_criteria": "The obligation contains 'be able to', 'be capable of' or 'be designed to'.",
        "exceptions": "These explicit workbook-prohibited phrases are lexical findings; preserve exact "
        "matching text.",
        "required_context": [],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R11": {
        "description_sha256": "c80930746a1bfb9f61bab526c236af378a18fc5cd016f763bf8345d21c4a41f0",
        "scope": "individual",
        "applicability": "At least one condition or qualification exists.",
        "pass_criteria": "Each distinct condition or qualification has a separate, clear clause.",
        "fail_criteria": "Conditions or qualifications are conflated so their scope is unclear.",
        "exceptions": "A single uncomplicated condition needs no additional clauses.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R12": {
        "description_sha256": "541b734e5726867b26fdcbdd5f8c5c62704f85f611a9d4e6f86a770243eb4fde",
        "scope": "individual",
        "applicability": "Every requirement.",
        "pass_criteria": "Grammar, spelling and punctuation are correct.",
        "fail_criteria": "A clear grammatical, spelling or punctuation error occurs.",
        "exceptions": "Approved acronyms, domain terms and valid technical notation are not spelling "
        "errors. Evaluate this identical group once.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R13": {
        "description_sha256": "541b734e5726867b26fdcbdd5f8c5c62704f85f611a9d4e6f86a770243eb4fde",
        "scope": "individual",
        "applicability": "Every requirement.",
        "pass_criteria": "Grammar, spelling and punctuation are correct.",
        "fail_criteria": "A clear grammatical, spelling or punctuation error occurs.",
        "exceptions": "Same decision as R12; original weight remains separately scored in source-preserving "
        "policy.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R14": {
        "description_sha256": "541b734e5726867b26fdcbdd5f8c5c62704f85f611a9d4e6f86a770243eb4fde",
        "scope": "individual",
        "applicability": "Every requirement.",
        "pass_criteria": "Grammar, spelling and punctuation are correct.",
        "fail_criteria": "A clear grammatical, spelling or punctuation error occurs.",
        "exceptions": "Same decision as R12; consolidation requires an explicitly selected policy.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R15": {
        "description_sha256": "5562d134741b2ece18cc4fc0433f63c8ea0d52e4b0d8e1c476e10c2efab9921f",
        "scope": "individual",
        "applicability": "A formal logical expression is used.",
        "pass_criteria": "Logical expressions follow a supplied convention, e.g. [X AND Y], [X OR Y], [X "
        "XOR Y], NOT[X OR Y].",
        "fail_criteria": "A formal expression departs from the defined convention or has unclear operator "
        "scope.",
        "exceptions": "Ordinary noun lists joined by 'and' are not formal logical expressions; absent "
        "required project convention yields UNKNOWN.",
        "required_context": ["style_guide"],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R16": {
        "description_sha256": "abf48677cdfb7ba1a0a65164cf5332d6d411b920674b577e47f8489fd0c443d4",
        "scope": "individual",
        "applicability": "Every requirement.",
        "pass_criteria": "The separate word 'not' is absent.",
        "fail_criteria": "The separate word 'not' occurs, including a legitimate negative limit under the "
        "strict source wording.",
        "exceptions": "This source-preserving lexical rule intentionally flags 'not exceed'; it does not "
        "imply the engineering bound is invalid.",
        "required_context": [],
        "method": "deterministic",
        "version": "2026.12.1",
    },
    "R17": {
        "description_sha256": "04cebd3d5c88f97d6b887f8789045f22512252216c593e596b3f6b078b25df34",
        "scope": "individual",
        "applicability": "An oblique '/' occurs.",
        "pass_criteria": "Every oblique belongs to a technical unit such as kg/m² or km/hr.",
        "fail_criteria": "An oblique substitutes for a word or gives alternatives outside a unit.",
        "exceptions": "Configured recognized unit ratios and compound units are allowed.",
        "required_context": [],
        "method": "deterministic",
        "version": "2026.12.1",
    },
    "R18": {
        "description_sha256": "fed07a410d1b9c169dfcaa9fb00fcb4d2c0c934a6afe5e15f2eac46f23bd95a4",
        "scope": "individual",
        "applicability": "Every requirement.",
        "pass_criteria": "Exactly one sentence expresses one thought with relevant conditions and "
        "qualifications.",
        "fail_criteria": "More than one sentence occurs, or a single sentence contains separate independent "
        "thoughts.",
        "exceptions": "Decimals and recognized abbreviations do not split sentences. One sentence still "
        "needs semantic atomicity review.",
        "required_context": [],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R19": {
        "description_sha256": "a87cb6e6cc0c22675d96ea446b3c0d4534237f079687dee278514c9062ccb180",
        "scope": "individual",
        "applicability": "A combinator joins clauses.",
        "pass_criteria": "The statement does not combine separate obligations through clause combinators.",
        "fail_criteria": "'And', 'or', or another combinator joins independently verifiable obligations in "
        "one statement.",
        "exceptions": "'And' joining nouns, a shared object list, or necessary complementary subclauses is "
        "not proof of separate obligations.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R20": {
        "description_sha256": "82028f4d98c7fe95f71ac9c8d2f926e043736281f122ad5f609f53d34598a377",
        "scope": "individual",
        "applicability": "A purpose or rationale phrase occurs.",
        "pass_criteria": "The requirement specifies the obligation without appended purpose rationale.",
        "fail_criteria": "A purpose phrase such as 'in order to' or 'so that' appends rationale to the "
        "obligation.",
        "exceptions": "Do not confuse a functional object or necessary acceptance condition with purpose "
        "rationale.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R21": {
        "description_sha256": "aca62524ce9cc335b62019c102a95718b2cf1ec188632163891fb42e4ad5573d",
        "scope": "individual",
        "applicability": "Parentheses or brackets occur.",
        "pass_criteria": "Parenthetical content is not subordinate explanatory requirement text.",
        "fail_criteria": "Parentheses/brackets contain subordinate narrative or a hidden obligation.",
        "exceptions": "Acronym expansions, technical units, mathematical notation and formal logic are "
        "allowed.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R22": {
        "description_sha256": "ff6b0e9fde3bf175dc6d99bc2eb3c0a51984c6ee1bf0c3b0b7363e77ebdf317c",
        "scope": "individual",
        "applicability": "An obligation refers to a set by a group noun.",
        "pass_criteria": "The members needed for verification are explicitly enumerated or bounded by a "
        "supplied complete reference.",
        "fail_criteria": "An undefined group noun leaves required members unknown.",
        "exceptions": "Do not invent group membership; a recognized singular entity is not automatically a "
        "group noun.",
        "required_context": ["glossary"],
        "method": "model",
        "version": "2026.12.1",
    },
    "R23": {
        "description_sha256": "22e321c735bfdbc612c155bc450c6d566e29cdb5089c30915a0d4f652a674f32",
        "scope": "contextual",
        "applicability": "The requirement describes complex behavior requiring a supporting model/diagram.",
        "pass_criteria": "It refers to an identifiable supporting model or diagram sufficient for that "
        "behavior.",
        "fail_criteria": "Complex behavior needs a model but a complete supplied model inventory and text "
        "demonstrate no such reference.",
        "exceptions": "Simple behavior is NOT_APPLICABLE; missing model inventory is UNKNOWN when the "
        "need/reference cannot be established.",
        "required_context": ["supporting_models"],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R24": {
        "description_sha256": "798cb96a9af6c669be9b34440e918b65ee839d45c525eeb5658f4ba68f89d9ac",
        "scope": "individual",
        "applicability": "A pronoun or indefinite pronoun occurs.",
        "pass_criteria": "Entities are named explicitly without unclear pronoun references.",
        "fail_criteria": "A pronoun/indefinite pronoun substitutes for a required explicit entity.",
        "exceptions": "Relative clauses with an unambiguous named antecedent require semantic assessment; "
        "substring matches inside words do not count.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R25": {
        "description_sha256": "4c1a201641c42841b1b19ee97cccc39891de6d2336eed02e84145d24c8fd57f2",
        "scope": "contextual",
        "applicability": "The requirement may depend on a heading for essential meaning.",
        "pass_criteria": "The statement identifies its entity and obligation independently of supplied "
        "headings.",
        "fail_criteria": "A supplied heading is essential to understand missing entity, condition or scope.",
        "exceptions": "Absent headings are UNKNOWN where dependence cannot be ruled out; headings providing "
        "navigation alone are harmless.",
        "required_context": ["headings"],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R26": {
        "description_sha256": "e8d9bd8d7d04412ae61efb93c6264861a7ebd34a7310a7bd9b4aa8b9f7d2cc16",
        "scope": "individual",
        "applicability": "An absolute or universal claim occurs.",
        "pass_criteria": "Any absolute is bounded, technically achievable and verifiable.",
        "fail_criteria": "An unachievable absolute such as unconditional 100% reliability cannot be "
        "satisfied or verified.",
        "exceptions": "'All' in a finite defined domain and bounded coverage are not automatically "
        "unachievable; 100% may be valid for a bounded count.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R27": {
        "description_sha256": "a48e5d40e9f6f30c7584af9918ffa36027b620e322b94d5948edd726b9673e90",
        "scope": "individual",
        "applicability": "The obligation has applicability conditions.",
        "pass_criteria": "Applicability conditions are explicit and have clear scope.",
        "fail_criteria": "A condition essential to application is implicit or ambiguous.",
        "exceptions": "An unconditional obligation does not require an invented condition.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R28": {
        "description_sha256": "a2296b8f22bd41c12149424280fdc809095b8d79c3b06c62c60701ac2ccda8d2",
        "scope": "individual",
        "applicability": "A condition governs one or more actions.",
        "pass_criteria": "A condition's proposition explicitly governs a single action.",
        "fail_criteria": "One condition governs a list of distinct independent actions or has unclear "
        "propositional scope.",
        "exceptions": "A compound noun object or inseparable response is not automatically a list of "
        "actions.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R29": {
        "description_sha256": "d60cc38298fc24a127e7cd17c28755c63ecca3259eb1f404d87c45efe30debb1",
        "scope": "contextual",
        "applicability": "Requirements require classification by problem/system aspect.",
        "pass_criteria": "The target is explicitly classified in the supplied classification reference.",
        "fail_criteria": "A complete supplied classification scheme omits the target or assigns a "
        "demonstrably incompatible class.",
        "exceptions": "Missing/incomplete classifications yield UNKNOWN; do not invent category names.",
        "required_context": ["classifications"],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R30": {
        "description_sha256": "c87d24047474e9e9f7823d3562b382e1482cb025e776623383748f7dc1accd4c",
        "scope": "requirement_set",
        "applicability": "The supplied requirement set has another requirement.",
        "pass_criteria": "No other source requirement states the same obligation with equivalent entity, "
        "action, conditions and scope.",
        "fail_criteria": "Another requirement duplicates the target obligation rather than complementing or "
        "refining it.",
        "exceptions": "Exclude the target's source row. Related network-isolation requirements are not "
        "duplicates unless obligations and scope are equivalent.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R31": {
        "description_sha256": "89b7ce73ea1ee3bcc7aa8220709f0f19a0ecce44ae3077f9937a07a5b86f5db4",
        "scope": "contextual",
        "applicability": "A design input specifies an implementation solution.",
        "pass_criteria": "For an applicable implementation constraint, supplied design rationale explicitly "
        "justifies why that solution is necessary.",
        "fail_criteria": "It imposes an implementation solution and a complete supplied rationale reference "
        "demonstrably lacks justification.",
        "exceptions": "A requirement that states only the problem or required outcome is NOT_APPLICABLE. Do "
        "not infer absence of rationale from an omitted reference; absent rationale yields "
        "UNKNOWN for solution constraints.",
        "required_context": ["design_rationale"],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R32": {
        "description_sha256": "7dd87aca9460fcff8040b29f165d93dc4020c26f4b1033f008326983511a17d3",
        "scope": "individual",
        "applicability": "Universal quantification uses 'all', 'any', or 'both'.",
        "pass_criteria": "The intended universal quantifier is expressed with 'each'.",
        "fail_criteria": "'All', 'any' or 'both' expresses universal quantification instead of 'each'.",
        "exceptions": "Nonuniversal 'any' in a condition and fixed names/titles are not automatically "
        "violations.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R33": {
        "description_sha256": "d75c339499f61e7732ee7ee0cfd5a5c67220739159cb0375f66aed48cd9fa0b5",
        "scope": "individual",
        "applicability": "A quantity has a verification/validation bound or range.",
        "pass_criteria": "Bounds/ranges are explicit and appropriate for the measured entity and "
        "verification.",
        "fail_criteria": "The specified quantity has ambiguous/inappropriate bounds or an essential bound "
        "is missing.",
        "exceptions": "A valid minimum or maximum alone does not require an arbitrary opposite bound; no "
        "acceptance threshold may be invented.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R34": {
        "description_sha256": "c3be50c84b342fd94ee1b55c463ce0f7403f266631c57ffe0052fd5bdb3c4ef9",
        "scope": "individual",
        "applicability": "The requirement specifies a performance attribute that needs a measurable target.",
        "pass_criteria": "The target is specific and objectively measurable for the performance attribute, "
        "either explicitly or through an unambiguously identified supplied standard.",
        "fail_criteria": "A performance claim such as 'silent' or 'fast' lacks a defined measurable "
        "criterion.",
        "exceptions": "Pure functional/capability obligations do not automatically need numeric performance "
        "targets; absence of a number alone is not failure. An unqualified reference to "
        "'standards' identifies no particular standard and cannot supply an invented "
        "acceptance threshold.",
        "required_context": ["standards"],
        "method": "model",
        "version": "2026.12.1",
    },
    "R35": {
        "description_sha256": "98b3b73e4cc81bda681d365cfd71c6bbab8bc3256d5984dccd9ecea5954f07bc",
        "scope": "individual",
        "applicability": "A temporal dependency or timing term occurs.",
        "pass_criteria": "The dependency names explicit events/states and any necessary timing bound.",
        "fail_criteria": "Indefinite temporal language leaves the dependency or required timing untestable.",
        "exceptions": "'Before deployment' can express an explicit event order without a numerical "
        "deadline; do not fail it only because of the word 'before'.",
        "required_context": [],
        "method": "model",
        "version": "2026.12.1",
    },
    "R36": {
        "description_sha256": "774541b336417204fd098d5752b477db354ad38bafb25c6dbfc62e30624ade27",
        "scope": "requirement_set",
        "applicability": "Terms occur across the supplied requirement set.",
        "pass_criteria": "The target uses terms with the same meaning as their other uses and supplied "
        "definitions.",
        "fail_criteria": "Evidence associates the target with an inconsistent term meaning/use in another "
        "source requirement.",
        "exceptions": "Do not charge every requirement for a global finding. Missing definitions yield "
        "UNKNOWN if meaning cannot be established.",
        "required_context": ["glossary"],
        "method": "model",
        "version": "2026.12.1",
    },
    "R37": {
        "description_sha256": "99782b0f3936dfa421e8cd86e1e7543bd19112acd12d87ffa1d5c5320a7646bf",
        "scope": "requirement_set",
        "applicability": "An acronym occurs in the target or a competing expansion affects it.",
        "pass_criteria": "Its acronyms use one consistent expansion across the supplied set and approved "
        "definitions.",
        "fail_criteria": "A target acronym has conflicting expansions or a complete approved reference "
        "demonstrably excludes it.",
        "exceptions": "Approved acronyms are allowed; do not invent expansions or assign a set-wide "
        "violation to unrelated requirements.",
        "required_context": ["acronyms"],
        "method": "model",
        "version": "2026.12.1",
    },
    "R38": {
        "description_sha256": "041c39f14472c6645fb94a55afab7d1ca772d9fd33786293c75e329d08e68b75",
        "scope": "individual",
        "applicability": "A shortened word or acronym occurs.",
        "pass_criteria": "No unapproved abbreviation is used.",
        "fail_criteria": "A genuine unapproved abbreviation replaces a full term.",
        "exceptions": "Approved acronyms, SI units and recognized technical units are exceptions; missing "
        "approval context yields UNKNOWN when decisive.",
        "required_context": ["acronyms"],
        "method": "model",
        "version": "2026.12.1",
    },
    "R39": {
        "description_sha256": "2d807b70cc7897d13e35c7c2ee7e00057c9c66251ccb7ae3f74e8b2e233f26a3",
        "scope": "contextual",
        "applicability": "Project style conventions apply.",
        "pass_criteria": "The target conforms to the supplied project-wide style guide.",
        "fail_criteria": "An explicit supplied style rule is violated by the target.",
        "exceptions": "An absent or empty guide cannot establish a style violation or compliance; do not "
        "invent style rules.",
        "required_context": ["style_guide"],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R40": {
        "description_sha256": "cf751b07980fc5f852f73c9732cf901b6598e237f968bcc4d625006f0de977c3",
        "scope": "requirement_set",
        "applicability": "A supplied classification/heading structure groups requirements by topic.",
        "pass_criteria": "The target's location is consistent with related requirements and the supplied "
        "grouping scheme.",
        "fail_criteria": "Evidence identifies the target as placed outside its required related group.",
        "exceptions": "Missing grouping scheme is UNKNOWN. Associate a finding only with demonstrably "
        "misplaced requirements.",
        "required_context": ["classifications", "headings"],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R41": {
        "description_sha256": "aa4408140cddacfec35920c78311a629aa722dffb68859b3ef6decdc0f11ec49",
        "scope": "requirement_set",
        "applicability": "A document/set structure or template is defined in a supplied style guide.",
        "pass_criteria": "The target's source placement and fields conform to that defined set structure.",
        "fail_criteria": "Evidence links the target to a missing/incorrect required structural field or "
        "placement.",
        "exceptions": "Do not apply an unsupported document-wide penalty to every requirement; absent set "
        "template yields UNKNOWN.",
        "required_context": ["style_guide", "headings"],
        "method": "hybrid",
        "version": "2026.12.1",
    },
    "R42": {
        "description_sha256": "9483cd4f23769fd198fabdc1cbf92023391a2b7b03d58dd3683bae0bda0600c6",
        "scope": "individual",
        "applicability": "Every requirement.",
        "pass_criteria": "All characters are letters, numbers, whitespace, ordinary punctuation, or allowed "
        "technical notation.",
        "fail_criteria": "An unsupported special/control character outside configured exceptions occurs.",
        "exceptions": "Unicode letters, valid unit symbols such as kg/m², °C, %, Greek variables, math "
        "operators and configured symbols are allowed.",
        "required_context": [],
        "method": "deterministic",
        "version": "2026.12.1",
    },
    "R43": {
        "description_sha256": "65273f11347c28a4d259bba4355456c2713f9a456201b2fc138ac0871ac99b74",
        "scope": "individual",
        "applicability": "Every requirement under the selected basic-template policy.",
        "pass_criteria": "The candidate matches '(The) <system name> shall <system response>'; under "
        "alternative policy a valid conditional template also qualifies.",
        "fail_criteria": "The basic template is absent/invalid under strict policy, or none of the accepted "
        "templates is valid under alternatives.",
        "exceptions": "Candidate recognition does not establish semantic quality; strict policy "
        "intentionally does not accept a conditional prefix solely as an alternative.",
        "required_context": [],
        "method": "deterministic",
        "version": "2026.12.1",
    },
    "R44": {
        "description_sha256": "30e00b6067c2315e258698faa5c93c14eb4cc54698721293421f4496f234befd",
        "scope": "individual",
        "applicability": "A When event-trigger template is attempted.",
        "pass_criteria": "When <nonempty trigger>, (the) <nonempty system> shall <nonempty response>.",
        "fail_criteria": "An attempted When template lacks a trigger, entity, shall or response.",
        "exceptions": "Other template types are NOT_APPLICABLE; template words inside an ordinary response "
        "do not trigger this rule.",
        "required_context": [],
        "method": "deterministic",
        "version": "2026.12.1",
    },
    "R45": {
        "description_sha256": "7341953907fc8df8e12cc8baa279676ca092bf2176cd6372dfb15b19b7e2e839",
        "scope": "individual",
        "applicability": "A While state template is attempted.",
        "pass_criteria": "While <nonempty state>, (the) <nonempty system> shall <nonempty response>.",
        "fail_criteria": "An attempted While template lacks a state, entity, shall or response.",
        "exceptions": "Other template types are NOT_APPLICABLE.",
        "required_context": [],
        "method": "deterministic",
        "version": "2026.12.1",
    },
    "R46": {
        "description_sha256": "e2f975624c4f74da1603ca00c4f04a83bc9a075fe1d6074b517bf403ed175df3",
        "scope": "individual",
        "applicability": "An If conditional template is attempted.",
        "pass_criteria": "If <nonempty condition>, (then) (the) <nonempty system> shall <nonempty response>.",
        "fail_criteria": "An attempted If template lacks a condition, entity, shall or response.",
        "exceptions": "Then is optional; other template types are NOT_APPLICABLE.",
        "required_context": [],
        "method": "deterministic",
        "version": "2026.12.1",
    },
    "R47": {
        "description_sha256": "5b2245be94eabd25dd33df6f828de64afedff1938d305f5e9aa1f42c1bf943e4",
        "scope": "individual",
        "applicability": "A Where optional-feature template is attempted.",
        "pass_criteria": "Where <nonempty feature>, (the) <nonempty system> shall <nonempty response>.",
        "fail_criteria": "An attempted Where template lacks a feature, entity, shall or response.",
        "exceptions": "Other template types are NOT_APPLICABLE.",
        "required_context": [],
        "method": "deterministic",
        "version": "2026.12.1",
    },
    "R48": {
        "description_sha256": "1351d5ce1ceed740bbb29243e0ab784aa12d24a23f66eff8baa4a1aaa8d13f70",
        "scope": "individual",
        "applicability": "Every requirement.",
        "pass_criteria": "At most two distinct sentences occur.",
        "fail_criteria": "More than two distinct sentences occur.",
        "exceptions": "Two sentences pass R48 even though they fail R18; decimals and recognized "
        "abbreviations do not create sentence boundaries.",
        "required_context": [],
        "method": "deterministic",
        "version": "2026.12.1",
    },
}
