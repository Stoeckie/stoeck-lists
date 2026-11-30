package org.tasks.caldav

// Reads the VTODOs that tests/test_live.py wrote (STOECK_LISTS_ICS_DIR, default /tmp/stoeck-ics) with Tasks.org's own
// parser and merge code, and checks what Tasks.org makes of them: a new task of the skill, and a Tasks.org task the
// skill completed, merged into Tasks.org's local copy as a sync does it (applyRemote(remote, local)).
// Not part of Tasks.org: copy it into kmp/src/jvmTest/kotlin/org/tasks/caldav/ of a Tasks.org checkout and run
//   ./gradlew :kmp:jvmTest --tests org.tasks.caldav.StoeckListsCheck -i
// then remove it again.

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.tasks.caldav.iCalendar.Companion.prodId
import org.tasks.caldav.iCalendar.Companion.reminders
import org.tasks.caldav.iCalendar.Companion.supportsReminders
import org.tasks.data.entity.Task
import java.io.File

class StoeckListsCheck {
    private fun parse(file: File) = iCalendar.fromVtodo(file.readText()).also { assertNotNull("${file.name} not parsed", it) }!!

    @Test
    fun tasksOrgReadsWhatTheSkillWrote() {
        val dir = File(System.getenv("STOECK_LISTS_ICS_DIR") ?: "/tmp/stoeck-ics")
        val files = dir.listFiles { f -> f.name.endsWith(".ics") }!!.sorted()
        val byTitle = files.associate { file ->
            val vtodo = parse(file)
            val task = Task().applyRemote(vtodo, null)
            println("%-16s completed=%-5s order=%s prio=%d prodIdOk=%s alarms=%d notes=%s".format(task.title,
                task.isCompleted, task.order, task.priority, file.readText().prodId()?.supportsReminders(),
                vtodo.reminders.size, task.notes))
            task.title!! to Triple(file, vtodo, task)
        }
        assertEquals(setOf("Hagelslag", "Pindakaas", "Sellotape (?)"), byTitle.keys)

        // new tasks of the skill: open, at the end of the hand-sorted list, no default reminders added
        for (title in listOf("Pindakaas", "Sellotape (?)")) {
            val (file, vtodo, task) = byTitle[title]!!
            assertTrue(!task.isCompleted)
            assertTrue("$title: PRODID must say reminders are synchronized",
                file.readText().prodId()?.supportsReminders() == true)
            assertTrue(vtodo.reminders.isEmpty())
            assertTrue(task.creationDate > 0 && task.modificationDate > 0)
        }
        assertEquals(4L, byTitle["Pindakaas"]!!.third.order)

        // the Tasks.org task the skill completed, as a fresh read and as a sync merge into Tasks.org's copy
        val (file, remote, fresh) = byTitle["Hagelslag"]!!
        assertTrue(fresh.isCompleted)
        assertTrue(fresh.completionDate > 0)
        val local = parse(File(dir, "local/" + file.name))
        val before = Task().applyRemote(local, null)
        assertTrue(!before.isCompleted)
        val merged = before.copy().applyRemote(remote, local)
        println("merged: completed=${merged.isCompleted} title=${merged.title} prio=${merged.priority} " +
            "notes=${merged.notes} order=${merged.order} alarms=${remote.reminders.size}")
        assertTrue(merged.isCompleted)
        assertEquals("Hagelslag", merged.title)
        assertEquals(Task.Priority.LOW, merged.priority)
        assertEquals("De pure, niet de melk", merged.notes)
        assertEquals(3L, merged.order)
        assertEquals(local.reminders, remote.reminders)
        assertEquals(local.categories.toList(), remote.categories.toList())
        assertEquals(before.creationDate, merged.creationDate)
    }
}
