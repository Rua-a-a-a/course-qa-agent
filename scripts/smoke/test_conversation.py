from app.agent.conversation import ConversationAgent


def main():
    agent = ConversationAgent()

    try:
        r1 = agent.run(
            "什么是软件危机？请依据教材回答并引用。"
        )

        print("Session:", r1.session_id)
        print("Turn 1:", r1.status)
        print(r1.answer)

        r2 = agent.run(
            "它有哪些典型表现？",
            session_id=r1.session_id,
        )

        print("\nTurn 2:", r2.status)
        print(r2.answer)

        assert r1.session_id == r2.session_id
        assert r1.citation_status == "verified"
        assert r2.citation_status == "verified"
        assert r2.history_turns == 2

        print("\nConversation smoke test: PASS")

    finally:
        agent.close()


if __name__ == "__main__":
    main()