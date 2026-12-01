from fastapi.testclient import TestClient


def _seeded_assignment(client: TestClient) -> dict:  # type: ignore[type-arg]
    return next(
        a
        for a in client.get("/api/v1/assignments").json()
        if a["title"].startswith("Term")
    )


def _submission_of(faculty: TestClient, assignment_id: str, name: str) -> str:
    rows = faculty.get(f"/api/v1/assignments/{assignment_id}/submissions").json()
    return next(r for r in rows if r["student"]["name"] == name)["submission"]["id"]


def test_student_cannot_read_another_students_submission(login) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    assignment = _seeded_assignment(faculty)
    kabir_sub = _submission_of(faculty, assignment["id"], "Kabir Singh")
    aarav = login("aarav@dim.edu")
    assert aarav.get(f"/api/v1/submissions/{kabir_sub}").status_code == 404
    assert aarav.post(f"/api/v1/submissions/{kabir_sub}/interview").status_code == 404
    assert (
        aarav.get(f"/api/v1/assignments/{assignment['id']}/submissions").status_code
        == 403
    )
    assert (
        aarav.get(f"/api/v1/assignments/{assignment['id']}/analytics").status_code
        == 403
    )


def test_student_cannot_act_as_faculty(login) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    assignment = _seeded_assignment(faculty)
    kabir_sub = _submission_of(faculty, assignment["id"], "Kabir Singh")
    kabir = login("kabir@dim.edu")
    assert (
        kabir.post(f"/api/v1/submissions/{kabir_sub}/release", json={}).status_code
        == 403
    )
    assert kabir.post(f"/api/v1/submissions/{kabir_sub}/evaluate").status_code == 403
    course = kabir.get("/api/v1/courses").json()[0]
    created = kabir.post(
        "/api/v1/assignments", json={"course_id": course["id"], "title": "Nope"}
    )
    assert created.status_code == 403
    assert kabir.get("/api/v1/admin/audit").status_code == 403


def test_other_tenant_cannot_see_anything(login) -> None:  # type: ignore[no-untyped-def]
    faculty = login("ananya.rao@dim.edu")
    assignment = _seeded_assignment(faculty)
    kabir_sub = _submission_of(faculty, assignment["id"], "Kabir Singh")
    outsider = login("faculty@northfield.edu")
    assert outsider.get("/api/v1/assignments").json() == []
    assert outsider.get(f"/api/v1/assignments/{assignment['id']}").status_code == 404
    assert outsider.get(f"/api/v1/submissions/{kabir_sub}").status_code == 404
    assert (
        outsider.post(
            f"/api/v1/submissions/{kabir_sub}/decisions",
            json={"decisions": [{"criterion_id": kabir_sub, "final_marks": 1}]},
        ).status_code
        == 404
    )
    dim_course = faculty.get("/api/v1/courses").json()[0]
    hijack = outsider.post(
        "/api/v1/assignments", json={"course_id": dim_course["id"], "title": "Hijack"}
    )
    assert hijack.status_code == 404


def test_faculty_cannot_manage_courses_they_do_not_teach(login) -> None:  # type: ignore[no-untyped-def]
    rao = login("ananya.rao@dim.edu")
    assignment = _seeded_assignment(rao)
    iyer = login("vikram.iyer@dim.edu")
    assert iyer.get(f"/api/v1/assignments/{assignment['id']}").status_code == 404
    assert all(
        a["id"] != assignment["id"] for a in iyer.get("/api/v1/assignments").json()
    )


def test_draft_assignments_are_hidden_from_students(login) -> None:  # type: ignore[no-untyped-def]
    student = login("aarav@dim.edu")
    titles = [a["title"] for a in student.get("/api/v1/assignments").json()]
    assert not any("Summer Internship" in t for t in titles)


def test_admin_sees_institution_but_cannot_grade(login) -> None:  # type: ignore[no-untyped-def]
    admin = login("admin@dim.edu")
    assignments = admin.get("/api/v1/assignments").json()
    assert len(assignments) == 2
    seeded = next(a for a in assignments if a["title"].startswith("Term"))
    rows = admin.get(f"/api/v1/assignments/{seeded['id']}/submissions").json()
    sid = next(r for r in rows if r["submission"])["submission"]["id"]
    assert admin.get(f"/api/v1/submissions/{sid}").status_code == 200
    assert admin.post(f"/api/v1/submissions/{sid}/release", json={}).status_code == 403
