import datetime as dt
import unittest

from stoeck_lists import ical, vtodo

NOW = dt.datetime(2026, 11, 29, 20, 15, 0, tzinfo=dt.timezone.utc)

# as Tasks.org writes a task (folded description, unknown X- lines, a VALARM, a parameter with a colon)
TASKS_ORG = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:+//IDN tasks.org//android-140300//EN\r\n"
    "BEGIN:VTODO\r\n"
    "DTSTAMP:20261120T101010Z\r\n"
    "UID:5517717718741617433\r\n"
    "CREATED:20261120T101000Z\r\n"
    "LAST-MODIFIED:20261120T101010Z\r\n"
    "SUMMARY:Hagelslag\r\n"
    "DESCRIPTION:De pure\\, niet de melk. Een hele lange beschrijving die gevouwen\r\n"
    "  moet worden omdat hij langer is dan vijfenzeventig octetten\r\n"
    "PRIORITY:9\r\n"
    "STATUS:NEEDS-ACTION\r\n"
    "X-APPLE-SORT-ORDER:3\r\n"
    "X-TASKS-ORG-SOMETHING;X-PARAM=\"a:b\":value;with;semicolons\r\n"
    "CATEGORIES:boodschappen\r\n"
    "BEGIN:VALARM\r\n"
    "TRIGGER;RELATED=END:PT0S\r\n"
    "ACTION:DISPLAY\r\n"
    "DESCRIPTION:Default Tasks.org description\r\n"
    "STATUS:IGNORED-INSIDE-ALARM\r\n"
    "END:VALARM\r\n"
    "END:VTODO\r\n"
    "END:VCALENDAR\r\n").encode()


class NewTest(unittest.TestCase):
    def test_new_task_has_what_tasks_org_needs(self):
        uid, content = vtodo.new_vtodo("Jus d'orange, 1 liter; vers", NOW, sort_order=7)
        text = content.decode()
        first_lines = text.split("\r\n")
        self.assertEqual(first_lines[:3], ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:" + vtodo.PRODID])
        self.assertIn("tasks.org", vtodo.PRODID)
        self.assertLessEqual(len(first_lines[2]), 75)
        todo = next(ical.parse(content).walk("VTODO"))
        for name in ("DTSTAMP", "UID", "CREATED", "LAST-MODIFIED", "STATUS", "SUMMARY"):
            self.assertIsNotNone(todo.get(name), name)
        self.assertEqual(todo.text("SUMMARY"), "Jus d'orange, 1 liter; vers")
        self.assertEqual(todo.text("UID"), uid)
        self.assertEqual(todo.text("STATUS"), "NEEDS-ACTION")
        self.assertEqual(todo.text("X-APPLE-SORT-ORDER"), "7")
        self.assertEqual(todo.text("CREATED"), "20261129T201500Z")
        v = vtodo.view(content)
        self.assertFalse(v.completed)
        self.assertEqual(v.sort_order, 7)


class CompleteTest(unittest.TestCase):
    def test_completes_and_keeps_everything_else(self):
        done = vtodo.complete(TASKS_ORG, NOW)
        before = TASKS_ORG.decode().split("\r\n")
        after = done.decode().split("\r\n")
        changed = {"STATUS:NEEDS-ACTION", "LAST-MODIFIED:20261120T101010Z", "DTSTAMP:20261120T101010Z"}
        # every other physical line is still there, in the same order, byte for byte (folding included)
        self.assertEqual([x for x in before if x not in changed],
                         [x for x in after if not x.startswith(("STATUS:COMPLETED", "COMPLETED:", "PERCENT-COMPLETE",
                                                                "LAST-MODIFIED:", "DTSTAMP:"))])
        todo = next(ical.parse(done).walk("VTODO"))
        self.assertEqual(todo.text("STATUS"), "COMPLETED")
        self.assertEqual(todo.text("COMPLETED"), "20261129T201500Z")
        self.assertEqual(todo.text("PERCENT-COMPLETE"), "100")
        self.assertEqual(todo.text("LAST-MODIFIED"), "20261129T201500Z")
        self.assertEqual(todo.text("DTSTAMP"), "20261129T201500Z")
        self.assertEqual(todo.text("CREATED"), "20261120T101000Z")
        self.assertEqual(len(todo.all("STATUS")), 1)
        self.assertEqual(todo.get("X-TASKS-ORG-SOMETHING").raw,
                         'X-TASKS-ORG-SOMETHING;X-PARAM="a:b":value;with;semicolons')
        # the alarm is untouched, also its odd STATUS line
        alarm = next(todo.walk("VALARM"))
        self.assertEqual(alarm.text("STATUS"), "IGNORED-INSIDE-ALARM")
        # the new properties come before the VALARM (properties before sub-components)
        self.assertLess(after.index("COMPLETED:20261129T201500Z"), after.index("BEGIN:VALARM"))
        self.assertTrue(vtodo.view(done).completed)

    def test_adds_missing_properties(self):
        minimal = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VTODO\r\nUID:1\r\nSUMMARY:Kaas\r\nEND:VTODO\r\nEND:VCALENDAR\r\n"
        done = vtodo.complete(minimal, NOW)
        lines = done.decode().split("\r\n")
        self.assertEqual(lines[:6], ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:x", "BEGIN:VTODO", "UID:1",
                                     "SUMMARY:Kaas"])
        for line in ("STATUS:COMPLETED", "COMPLETED:20261129T201500Z", "PERCENT-COMPLETE:100",
                     "LAST-MODIFIED:20261129T201500Z", "DTSTAMP:20261129T201500Z"):
            self.assertIn(line, lines)
        self.assertEqual(lines[-3:], ["END:VTODO", "END:VCALENDAR", ""])

    def test_lf_only_and_other_components(self):
        text = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:x\nBEGIN:VTIMEZONE\nTZID:Europe/Amsterdam\nEND:VTIMEZONE\n"
                "BEGIN:VTODO\nUID:2\nSUMMARY:Melk\nSTATUS:IN-PROCESS\nPERCENT-COMPLETE:40\nEND:VTODO\n"
                "END:VCALENDAR\n").encode()
        done = vtodo.complete(text, NOW)
        todo = next(ical.parse(done).walk("VTODO"))
        self.assertEqual(todo.text("STATUS"), "COMPLETED")
        self.assertEqual(todo.text("PERCENT-COMPLETE"), "100")
        self.assertEqual(next(ical.parse(done).walk("VTIMEZONE")).text("TZID"), "Europe/Amsterdam")

    def test_not_a_task(self):
        with self.assertRaises(ValueError):
            vtodo.complete(b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n", NOW)
        self.assertIsNone(vtodo.view(b"\xff\xfe garbage"))

    def test_refold_is_the_same_icalendar(self):
        done = vtodo.complete(TASKS_ORG, NOW)
        for attempt in range(1, 4):
            self.assertEqual(ical.normalized(vtodo.refold(done, attempt)), ical.normalized(done))


if __name__ == "__main__":
    unittest.main()
