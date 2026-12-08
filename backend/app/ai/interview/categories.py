"""The 19 interview categories and how they relate to taxonomy skills."""

from __future__ import annotations

from dataclasses import dataclass

from app.models.enums import QuestionCategory as C


@dataclass(frozen=True, slots=True)
class CategoryInfo:
    label: str
    # Taxonomy keys that make this category relevant to a job or resume.
    skills: tuple[str, ...]
    # "core" categories (DSA, DBMS, OS, networks) are relevant to most software roles.
    core: bool = False
    # project / hr / behavioral questions are about the candidate, not a technology.
    personal: bool = False


CATEGORIES: dict[C, CategoryInfo] = {
    C.DSA: CategoryInfo("Data structures & algorithms", (), core=True),
    C.CPP: CategoryInfo("C++", ("cpp",)),
    C.JAVA: CategoryInfo("Java", ("java", "spring", "kotlin")),
    C.PYTHON: CategoryInfo("Python", ("python", "django", "flask", "fastapi", "pandas")),
    C.JAVASCRIPT: CategoryInfo("JavaScript", ("javascript", "typescript")),
    C.REACT: CategoryInfo("React", ("react", "nextjs")),
    C.NEXTJS: CategoryInfo("Next.js", ("nextjs",)),
    C.NODEJS: CategoryInfo("Node.js", ("nodejs", "express", "nestjs")),
    C.FASTAPI: CategoryInfo("FastAPI", ("fastapi",)),
    C.SQL: CategoryInfo("SQL", ("sql", "postgresql", "mysql", "sql-server", "sqlite")),
    C.DBMS: CategoryInfo("DBMS", ("postgresql", "mysql", "mongodb", "redis"), core=True),
    C.OPERATING_SYSTEMS: CategoryInfo("Operating systems", ("linux",), core=True),
    C.COMPUTER_NETWORKS: CategoryInfo("Computer networks", ("rest-api",), core=True),
    C.SYSTEM_DESIGN: CategoryInfo(
        "System design", ("microservices", "kafka", "redis", "kubernetes", "aws", "docker")
    ),
    C.AI_ML: CategoryInfo(
        "AI / ML",
        ("machine-learning", "deep-learning", "scikit-learn", "pytorch", "tensorflow", "pandas"),
    ),
    C.RAG_LLM: CategoryInfo("RAG & LLMs", ("llm", "langchain", "rag", "nlp")),
    C.PROJECT: CategoryInfo("Project deep-dive", (), personal=True),
    C.HR: CategoryInfo("HR", (), personal=True),
    C.BEHAVIORAL: CategoryInfo("Behavioral", (), personal=True),
}


def label(category: C) -> str:
    return CATEGORIES[category].label
