"""

Copyright (c) 2020-2025 Alex Forencich

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.

"""

import itertools
import logging
import os
import random
import sys

import pytest
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer
from cocotb_tools.runner import get_runner

from cocotbext.axi import AxiBus, AxiBurstType, AxiMaster, AxiRam


class TB:
    def __init__(self, dut, read_interleave=1):
        self.dut = dut

        self.log = logging.getLogger("cocotb.tb")
        self.log.setLevel(logging.DEBUG)

        cocotb.start_soon(Clock(dut.clk, 2, units="ns").start())

        self.axi_master = AxiMaster(AxiBus.from_prefix(dut, "axi"), dut.clk, dut.rst)
        self.axi_ram = AxiRam(AxiBus.from_prefix(dut, "axi"), dut.clk, dut.rst, size=2**16, read_interleave=read_interleave)

        self.axi_ram.write_if.log.setLevel(logging.DEBUG)
        self.axi_ram.read_if.log.setLevel(logging.DEBUG)

    def set_idle_generator(self, generator=None):
        if generator:
            self.axi_master.write_if.aw_channel.set_pause_generator(generator())
            self.axi_master.write_if.w_channel.set_pause_generator(generator())
            self.axi_master.read_if.ar_channel.set_pause_generator(generator())
            self.axi_ram.write_if.b_channel.set_pause_generator(generator())
            self.axi_ram.read_if.r_channel.set_pause_generator(generator())

    def set_backpressure_generator(self, generator=None):
        if generator:
            self.axi_master.write_if.b_channel.set_pause_generator(generator())
            self.axi_master.read_if.r_channel.set_pause_generator(generator())
            self.axi_ram.write_if.aw_channel.set_pause_generator(generator())
            self.axi_ram.write_if.w_channel.set_pause_generator(generator())
            self.axi_ram.read_if.ar_channel.set_pause_generator(generator())

    async def cycle_reset(self):
        self.dut.rst.setimmediatevalue(0)
        await RisingEdge(self.dut.clk)
        await RisingEdge(self.dut.clk)
        self.dut.rst.value = 1
        await RisingEdge(self.dut.clk)
        await RisingEdge(self.dut.clk)
        self.dut.rst.value = 0
        await RisingEdge(self.dut.clk)
        await RisingEdge(self.dut.clk)


max_burst_size = 1

if getattr(cocotb, 'top', None) is not None:
    data_width = len(cocotb.top.axi_wdata)
    byte_lanes = data_width // 8
    max_burst_size = (byte_lanes-1).bit_length()


def cycle_pause():
    return itertools.cycle([1, 1, 1, 0])


@cocotb.test()
@cocotb.parametrize(
    ("idle_inserter", [None, cycle_pause]),
    ("backpressure_inserter", [None, cycle_pause]),
    ("size", [None]+list(range(max_burst_size))),
)
async def run_test_write(dut, idle_inserter=None, backpressure_inserter=None, size=None):

    tb = TB(dut)

    byte_lanes = tb.axi_master.write_if.byte_lanes
    max_burst_size = tb.axi_master.write_if.max_burst_size

    if size is None:
        size = max_burst_size

    await tb.cycle_reset()

    tb.set_idle_generator(idle_inserter)
    tb.set_backpressure_generator(backpressure_inserter)

    for length in list(range(1, byte_lanes*2))+[1024]:
        for offset in list(range(byte_lanes))+list(range(4096-byte_lanes, 4096)):
            tb.log.info("length %d, offset %d", length, offset)
            addr = offset+0x1000
            test_data = bytearray([x % 256 for x in range(length)])

            tb.axi_ram.write(addr-128, b'\xaa'*(length+256))

            await tb.axi_master.write(addr, test_data, size=size)

            tb.log.debug("%s", tb.axi_ram.hexdump_str((addr & ~0xf)-16, (((addr & 0xf)+length-1) & ~0xf)+48))

            assert tb.axi_ram.read(addr, length) == test_data
            assert tb.axi_ram.read(addr-1, 1) == b'\xaa'
            assert tb.axi_ram.read(addr+length, 1) == b'\xaa'

    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


@cocotb.test()
@cocotb.parametrize(
    ("idle_inserter", [None, cycle_pause]),
    ("backpressure_inserter", [None, cycle_pause]),
    ("size", [None]+list(range(max_burst_size))),
)
async def run_test_read(dut, idle_inserter=None, backpressure_inserter=None, size=None):

    tb = TB(dut)

    byte_lanes = tb.axi_master.write_if.byte_lanes
    max_burst_size = tb.axi_master.write_if.max_burst_size

    if size is None:
        size = max_burst_size

    await tb.cycle_reset()

    tb.set_idle_generator(idle_inserter)
    tb.set_backpressure_generator(backpressure_inserter)

    for length in list(range(1, byte_lanes*2))+[1024]:
        for offset in list(range(byte_lanes))+list(range(4096-byte_lanes, 4096)):
            tb.log.info("length %d, offset %d", length, offset)
            addr = offset+0x1000
            test_data = bytearray([x % 256 for x in range(length)])

            tb.axi_ram.write(addr, test_data)

            data = await tb.axi_master.read(addr, length, size=size)

            assert data.data == test_data

    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


@cocotb.test()
async def run_test_write_words(dut):

    tb = TB(dut)

    byte_lanes = tb.axi_master.write_if.byte_lanes

    await tb.cycle_reset()

    for length in list(range(1, 4)):
        for offset in list(range(byte_lanes)):
            tb.log.info("length %d, offset %d", length, offset)
            addr = offset+0x1000

            test_data = bytearray([x % 256 for x in range(length)])
            event = tb.axi_master.init_write(addr, test_data)
            await event.wait()
            assert tb.axi_ram.read(addr, length) == test_data

            test_data = bytearray([x % 256 for x in range(length)])
            await tb.axi_master.write(addr, test_data)
            assert tb.axi_ram.read(addr, length) == test_data

            test_data = [x * 0x1001 for x in range(length)]
            await tb.axi_master.write_words(addr, test_data)
            assert tb.axi_ram.read_words(addr, length) == test_data

            test_data = [x * 0x10200201 for x in range(length)]
            await tb.axi_master.write_dwords(addr, test_data)
            assert tb.axi_ram.read_dwords(addr, length) == test_data

            test_data = [x * 0x1020304004030201 for x in range(length)]
            await tb.axi_master.write_qwords(addr, test_data)
            assert tb.axi_ram.read_qwords(addr, length) == test_data

            test_data = 0x01*length
            await tb.axi_master.write_byte(addr, test_data)
            assert tb.axi_ram.read_byte(addr) == test_data

            test_data = 0x1001*length
            await tb.axi_master.write_word(addr, test_data)
            assert tb.axi_ram.read_word(addr) == test_data

            test_data = 0x10200201*length
            await tb.axi_master.write_dword(addr, test_data)
            assert tb.axi_ram.read_dword(addr) == test_data

            test_data = 0x1020304004030201*length
            await tb.axi_master.write_qword(addr, test_data)
            assert tb.axi_ram.read_qword(addr) == test_data

    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


@cocotb.test()
async def run_test_read_words(dut):

    tb = TB(dut)

    byte_lanes = tb.axi_master.write_if.byte_lanes

    await tb.cycle_reset()

    for length in list(range(1, 4)):
        for offset in list(range(byte_lanes)):
            tb.log.info("length %d, offset %d", length, offset)
            addr = offset+0x1000

            test_data = bytearray([x % 256 for x in range(length)])
            tb.axi_ram.write(addr, test_data)
            event = tb.axi_master.init_read(addr, length)
            await event.wait()
            assert event.data.data == test_data

            test_data = bytearray([x % 256 for x in range(length)])
            tb.axi_ram.write(addr, test_data)
            assert (await tb.axi_master.read(addr, length)).data == test_data

            test_data = [x * 0x1001 for x in range(length)]
            tb.axi_ram.write_words(addr, test_data)
            assert await tb.axi_master.read_words(addr, length) == test_data

            test_data = [x * 0x10200201 for x in range(length)]
            tb.axi_ram.write_dwords(addr, test_data)
            assert await tb.axi_master.read_dwords(addr, length) == test_data

            test_data = [x * 0x1020304004030201 for x in range(length)]
            tb.axi_ram.write_qwords(addr, test_data)
            assert await tb.axi_master.read_qwords(addr, length) == test_data

            test_data = 0x01*length
            tb.axi_ram.write_byte(addr, test_data)
            assert await tb.axi_master.read_byte(addr) == test_data

            test_data = 0x1001*length
            tb.axi_ram.write_word(addr, test_data)
            assert await tb.axi_master.read_word(addr) == test_data

            test_data = 0x10200201*length
            tb.axi_ram.write_dword(addr, test_data)
            assert await tb.axi_master.read_dword(addr) == test_data

            test_data = 0x1020304004030201*length
            tb.axi_ram.write_qword(addr, test_data)
            assert await tb.axi_master.read_qword(addr) == test_data

    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)

@cocotb.test()
@cocotb.parametrize(
    ("idle_inserter", [None, cycle_pause]),
    ("backpressure_inserter", [None, cycle_pause]),
    ("size", [None]+list(range(max_burst_size))),
)
async def run_stress_test(dut, idle_inserter=None, backpressure_inserter=None, size=None):

    tb = TB(dut)

    max_burst_size = tb.axi_master.write_if.max_burst_size

    if size is None:
        size = max_burst_size

    await tb.cycle_reset()

    tb.set_idle_generator(idle_inserter)
    tb.set_backpressure_generator(backpressure_inserter)

    async def worker(master, offset, aperture, count=16):
        for k in range(count):
            length = random.randint(1, min(512, aperture))
            addr = offset+random.randint(0, aperture-length)
            test_data = bytearray([x % 256 for x in range(length)])

            await Timer(random.randint(1, 100), 'ns')

            await master.write(addr, test_data, size=size)

            await Timer(random.randint(1, 100), 'ns')

            data = await master.read(addr, length, size=size)
            assert data.data == test_data

    workers = []

    for k in range(16):
        workers.append(cocotb.start_soon(worker(tb.axi_master, k*0x1000, 0x1000, count=16)))

    while workers:
        await workers.pop(0).join()

    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


@cocotb.test()
async def run_test_read_interleave(dut):

    tb = TB(dut, read_interleave=4)

    await tb.cycle_reset()

    # preload four windows with distinct patterns
    read_len = 64
    patterns = []

    for k in range(4):
        ram_addr = 0x100 + k*0x100
        fill = bytes([0xa0 + k]) * read_len
        tb.axi_ram.write(ram_addr, fill)
        patterns.append(fill)

    # monitor accepted R beats to confirm interleaving actually occurred
    r_seq = []

    async def r_monitor():
        while True:
            await RisingEdge(dut.clk)
            if dut.axi_rvalid.value == 1 and dut.axi_rready.value == 1:
                r_seq.append(int(dut.axi_rid.value))

    cocotb.start_soon(r_monitor())

    # four concurrent reads with distinct IDs; the RAM model interleaves their
    # beats on the wire and the master must reassemble each transaction
    tasks = []

    for k in range(4):
        coros = tb.axi_master.read(0x100 + k*0x100, read_len, arid=k)
        tasks.append((k, cocotb.start_soon(coros)))

    results = {}

    for k, task in tasks:
        await task.join()
        results[k] = task.result()

    for k, resp in results.items():
        assert bytes(resp.data) == patterns[k], f"transaction {k} data mismatch under read interleaving"

    tb.log.info("R beat rid sequence: %s", r_seq)

    # interleaving occurred iff some rid appears in more than one contiguous run
    runs = {}
    prev = None
    for rid in r_seq:
        if rid != prev:
            runs[rid] = runs.get(rid, 0) + 1
        prev = rid

    assert any(v > 1 for v in runs.values()), "no rid alternation observed - interleaving not exercised"

    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


@cocotb.test()
async def run_test_read_interleave_same_id(dut):

    # small queue count so the hold-on-accept path is exercised as well
    tb = TB(dut, read_interleave=2)

    await tb.cycle_reset()

    # monitor accepted R beats for interleaving checks
    r_seq = []

    async def r_monitor():
        while True:
            await RisingEdge(dut.clk)
            if dut.axi_rvalid.value == 1 and dut.axi_rready.value == 1:
                r_seq.append(int(dut.axi_rid.value))

    cocotb.start_soon(r_monitor())

    read_len = 64
    patterns = []

    for k in range(4):
        ram_addr = 0x100 + k*0x100
        fill = bytes([0xb0 + k]) * read_len
        tb.axi_ram.write(ram_addr, fill)
        patterns.append(fill)

    for k in range(5):
        ram_addr = 0x400 + k*0x100
        fill = bytes([0xc0 + k]) * read_len
        tb.axi_ram.write(ram_addr, fill)
        patterns.append(fill)

    for k in range(3):
        ram_addr = 0x900 + k*0x100
        fill = bytes([0xd0 + k]) * read_len
        tb.axi_ram.write(ram_addr, fill)
        patterns.append(fill)

    # phase 1: several concurrent reads sharing one RID; all must be accepted
    # (appended to that RID's queue) and returned in order with correct data
    tasks = []

    for k in range(3):
        coros = tb.axi_master.read(0x100 + k*0x100, read_len, arid=7)
        tasks.append((k, cocotb.start_soon(coros)))

    results = {}

    for k, task in tasks:
        await task.join()
        results[k] = task.result()

    for k, resp in results.items():
        assert bytes(resp.data) == patterns[k], f"same-id transaction {k} data mismatch"

    # phase 2: more distinct RIDs than queues; acceptance must hold off until
    # queues drain, then resume with all data intact
    tasks = []

    for k in range(5):
        coros = tb.axi_master.read(0x400 + k*0x100, read_len, arid=0x10+k)
        tasks.append((k+4, cocotb.start_soon(coros)))

    results = {}

    for k, task in tasks:
        await task.join()
        results[k] = task.result()

    for k, resp in results.items():
        assert bytes(resp.data) == patterns[k], f"transaction {k} data mismatch under queue hold-off"

    # phase 3: change the interleave depth dynamically mid-operation; shrink
    # to a single queue and verify transactions still complete correctly
    tb.axi_ram.read_if.read_interleave = 1

    tasks = []

    for k in range(2):
        coros = tb.axi_master.read(0x400 + k*0x100, read_len, arid=0x20+k)
        tasks.append((k+4, cocotb.start_soon(coros)))

    results = {}

    for k, task in tasks:
        await task.join()
        results[k] = task.result()

    for k, resp in results.items():
        assert bytes(resp.data) == patterns[k], f"transaction {k} data mismatch after shrinking interleave depth"

    # grow back to multiple queues; concurrent distinct-id reads must
    # interleave again with correct data
    tb.axi_ram.read_if.read_interleave = 4

    r_seq.clear()

    tasks = []

    for k in range(3):
        coros = tb.axi_master.read(0x900 + k*0x100, read_len, arid=0x30+k)
        tasks.append((k+9, cocotb.start_soon(coros)))

    results = {}

    for k, task in tasks:
        await task.join()
        results[k] = task.result()

    for k, resp in results.items():
        assert bytes(resp.data) == patterns[k], f"transaction {k} data mismatch after growing interleave depth"

    runs = {}
    prev = None
    for rid in r_seq:
        if rid != prev:
            runs[rid] = runs.get(rid, 0) + 1
        prev = rid

    assert any(v > 1 for v in runs.values()), "interleaving did not resume after growing interleave depth"

    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


def wrap_beat_addrs(start, num_bytes, length):
    # reference implementation of AXI WRAP burst beat addresses, independent
    # of the models under test: beats increment by the transfer size and wrap
    # to the aligned boundary below when the top of the region is reached
    total = num_bytes*length
    lower = (start // total) * total
    upper = lower + total
    addrs = []
    cur = start
    for n in range(length):
        addrs.append(cur)
        cur += num_bytes
        if cur == upper:
            cur = lower
    return addrs


@cocotb.test()
@cocotb.parametrize(
    ("size", [None]+list(range(max_burst_size))),
)
async def run_test_wrap(dut, size=None):

    tb = TB(dut)

    if size is None:
        size = max_burst_size

    num_bytes = 2**size

    await tb.cycle_reset()

    base = 0x8000

    for beats in (2, 4, 8, 16):
        total = num_bytes*beats

        # canaries around the working region to catch stray beat placement
        pre_fill = bytes([0xc0 + i % 16 for i in range(32)])
        tb.axi_ram.write(base-32, pre_fill)
        tb.axi_ram.write(base+total, pre_fill)

        for pre in range(1, beats):
            # critical word first style: `pre` beats at the top of the wrap
            # region, the remainder wraps to the bottom
            start = base + total - pre*num_bytes

            test_data = bytearray([(i*11 + 3) % 256 for i in range(total)])

            await tb.axi_master.write(start, test_data, burst=AxiBurstType.WRAP, size=size)

            addrs = wrap_beat_addrs(start, num_bytes, beats)

            # every beat must land at its spec address with the right bytes
            for n, addr in enumerate(addrs):
                expected = bytes(test_data[n*num_bytes:(n+1)*num_bytes])
                actual = bytes(tb.axi_ram.read(addr, num_bytes))
                assert actual == expected, f"beat {n} misplaced: addr 0x{addr:x}, got {actual.hex()} want {expected.hex()}"

            # canaries untouched
            assert bytes(tb.axi_ram.read(base-32, 32)) == pre_fill
            assert bytes(tb.axi_ram.read(base+total, 32)) == pre_fill

            # read back through the master from the wrapped start; beat order
            # must round trip
            resp = await tb.axi_master.read(start, total, burst=AxiBurstType.WRAP, size=size)
            assert bytes(resp.data) == bytes(test_data), "wrapped readback mismatch"

            # read back from a different offset within the region; expectation
            # derived from direct memory reads in wrap order
            start2 = base + ((pre + 1) % beats)*num_bytes
            addrs2 = wrap_beat_addrs(start2, num_bytes, beats)
            expected2 = b''.join(bytes(tb.axi_ram.read(a, num_bytes)) for a in addrs2)
            resp = await tb.axi_master.read(start2, total, burst=AxiBurstType.WRAP, size=size)
            assert bytes(resp.data) == expected2, "offset wrapped readback mismatch"

    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


@cocotb.test()
@cocotb.parametrize(
    ("size", [None]+list(range(max_burst_size))),
)
async def run_test_fixed(dut, size=None):

    tb = TB(dut)

    byte_lanes = tb.axi_master.write_if.byte_lanes

    if size is None:
        size = max_burst_size

    num_bytes = 2**size

    await tb.cycle_reset()

    base = 0x8000

    for beats in (1, 2, 3, 4, 8, 16):
        total = num_bytes*beats

        # lane offsets within the word that are multiples of the transfer size;
        # start addresses stay aligned to the transfer so the beat count is
        # exact
        for off in range(0, byte_lanes, num_bytes):
            addr = base+off

            tb.log.info("beats %d, offset %d", beats, off)

            # canary around the working region to catch stray beat placement
            pre_fill = bytes([0xc0 + i % 16 for i in range(96)])
            tb.axi_ram.write(base-32, pre_fill)

            # every beat carries distinct data; under a FIXED burst all beats
            # land on the same address, so the final memory contents must be
            # the last beat's data with everything else untouched (had the
            # beats advanced like an INCR burst, earlier beats' data would show
            # up in the canary region)
            test_data = bytearray([(i*13 + 7) % 256 for i in range(total)])

            await tb.axi_master.write(addr, test_data, burst=AxiBurstType.FIXED, size=size)

            post = bytes(tb.axi_ram.read(base-32, 96))
            rel = off + 32
            assert post[:rel] == pre_fill[:rel], f"beat strayed low: addr 0x{base+off:x}"
            assert post[rel:rel+num_bytes] == bytes(test_data[-num_bytes:]), \
                f"fixed write mismatch at addr 0x{addr:x}, got {post[rel:rel+num_bytes].hex()} want {bytes(test_data[-num_bytes:]).hex()}"
            assert post[rel+num_bytes:] == pre_fill[rel+num_bytes:], f"beat strayed high: addr 0x{base+off:x}"

            # a FIXED read returns the same data on every beat; expectation
            # derived from a direct memory read
            expected = bytes(tb.axi_ram.read(addr, num_bytes))*beats

            resp = await tb.axi_master.read(addr, total, burst=AxiBurstType.FIXED, size=size)

            assert len(resp.data) == total, f"fixed read returned {len(resp.data)} bytes, want {total}"
            assert bytes(resp.data) == expected, "fixed readback mismatch"

            # reads must not modify memory
            assert bytes(tb.axi_ram.read(base-32, 96)) == post

    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


# cocotb-test

tests_dir = os.path.dirname(__file__)


@pytest.mark.parametrize("data_w", [8, 16, 32])
def test_axi(request, data_w):
    dut = "test_axi"
    module = os.path.splitext(os.path.basename(__file__))[0]
    toplevel = dut

    sources = [
        os.path.join(tests_dir, f"{dut}.v"),
    ]

    parameters = {}

    parameters['DATA_W'] = data_w
    parameters['ADDR_W'] = 32
    parameters['STRB_W'] = parameters['DATA_W'] // 8
    parameters['ID_W'] = 8
    parameters['AWUSER_W'] = 1
    parameters['WUSER_W'] = 1
    parameters['BUSER_W'] = 1
    parameters['ARUSER_W'] = 1
    parameters['RUSER_W'] = 1

    extra_env = {f'PARAM_{k}': str(v) for k, v in parameters.items()}

    sim_build = os.path.join(tests_dir, "sim_build",
        request.node.name.replace('[', '-').replace(']', ''))

    timescale = ("1ns", "1ns")
    sim = os.getenv("SIM", "icarus")
    waves = bool(int(os.getenv("WAVES", 0)))

    sys.path.append(tests_dir)

    runner = get_runner(sim)
    runner.build(
        sources=sources,
        hdl_toplevel=toplevel,
        parameters=parameters,
        always=True,
        build_dir=sim_build,
        timescale=timescale,
        waves=waves,
    )
    runner.test(
        hdl_toplevel=toplevel,
        test_module=module,
        parameters=parameters,
        extra_env=extra_env,
        build_dir=sim_build,
        timescale=timescale,
        waves=waves,
    )
