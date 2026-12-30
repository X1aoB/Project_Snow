package com.projectsnow.mobile

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class TransferTest {
    @get:Rule val temp = TemporaryFolder()

    @Test fun completedOutputHasExactBytesAndLivesUntilThePickerFinishes() {
        val transfer = Transfer(temp.root)
        val block = ByteArray(Policy.MAX_CHUNK) { it.toByte() }
        transfer.begin("记录.abc", "application/json", block.size + 1)
        transfer.write(block)
        transfer.write(byteArrayOf(1))
        val result = transfer.finish()
        transfer.abort()
        assertEquals(temp.root.canonicalFile, checkNotNull(result.file.parentFile).canonicalFile)
        assertEquals("记录.json", result.name)
        assertArrayEquals(block + byteArrayOf(1), result.file.readBytes())
        assertThrows(IllegalStateException::class.java) { transfer.finish() }
    }

    @Test fun rejectsExcessiveOrPartialTransfersAndRemovesTemporaryData() {
        val transfer = Transfer(temp.root)
        for (size in listOf(-1, 0, Policy.MAX_FILE + 1)) {
            assertThrows(IllegalArgumentException::class.java) { transfer.begin("a", "text/plain", size) }
        }
        transfer.begin("a", "text/plain", Policy.MAX_FILE)
        assertThrows(IllegalArgumentException::class.java) { transfer.write(ByteArray(Policy.MAX_CHUNK + 1)) }
        assertThrows(IllegalArgumentException::class.java) { transfer.write(ByteArray(0)) }
        transfer.begin("b", "text/plain", 2)
        assertEquals(1, temp.root.listFiles()!!.size)
        assertThrows(IllegalArgumentException::class.java) { transfer.write(ByteArray(3)) }
        transfer.write(ByteArray(1))
        assertThrows(IllegalStateException::class.java) { transfer.finish() }
        transfer.abort()
        assertTrue(temp.root.listFiles()!!.isEmpty())
    }
}
