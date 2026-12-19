package com.timebox.android.ui.types

import com.timebox.android.data.TaskType
import org.junit.Assert.assertEquals
import org.junit.Test

class TaskTypeSearchTest {
    private val groups = listOf(
        TypeGroup("coding", listOf(TaskType(1, "coding", 0), TaskType(2, "coding/ai", 0))),
        TypeGroup("exercise", listOf(TaskType(3, "exercise/cardio", 0))),
    )

    @Test
    fun `outline keeps descendants before similarly named siblings`() {
        val paths = listOf("coding", "coding/ai", "coding/ai/tools", "coding/ai research", "coding/ai-tools")
        val types = paths.reversed().mapIndexed { id, name -> TaskType(id, name, 0) }
        assertEquals(paths, groupTaskTypes(types).single().items.map { it.name })
    }

    @Test
    fun `nested branches retain their own state through parent toggles and search`() {
        val paths = listOf("coding", "coding/ai", "coding/ai/tools", "coding/ai research", "exercise")
        val types = paths.mapIndexed { id, name -> TaskType(id, name, 0) }
        fun TypesUiState.rows() = visibleGroups.flatMap { group -> group.items.map { it.name } }

        val all = TypesUiState(groups = groupTaskTypes(types))
        val nested = all.toggleBranch(1)
        assertEquals(paths - "coding/ai/tools", nested.rows())
        val closed = nested.toggleBranch(0)
        assertEquals(listOf("coding", "exercise"), closed.rows())
        val search = closed.copy(input = "tools")
        assertEquals(listOf("coding/ai/tools"), search.rows())
        val cleared = search.copy(input = "")
        assertEquals(closed.rows(), cleared.rows())
        assertEquals(nested.rows(), cleared.toggleBranch(0).rows())
        assertEquals(paths, cleared.toggleBranch(0).toggleBranch(1).rows())
    }

    private fun visible(input: String) =
        TypesUiState(groups = groups, input = input).visibleGroups.map { g -> g.root to g.items.map { it.name } }

    @Test
    fun `blank input shows every type`() {
        assertEquals(listOf("coding" to listOf("coding", "coding/ai"), "exercise" to listOf("exercise/cardio")), visible("  "))
    }

    @Test
    fun `input narrows to matching types and drops empty groups`() {
        assertEquals(listOf("coding" to listOf("coding", "coding/ai")), visible("Cod"))
        assertEquals(listOf("coding" to listOf("coding/ai")), visible("ai"))
        assertEquals(listOf("exercise" to listOf("exercise/cardio")), visible("card"))
    }

    @Test
    fun `no match leaves nothing visible`() {
        assertEquals(emptyList<Pair<String, List<String>>>(), visible("nomatchxyz"))
    }
}
