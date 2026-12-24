@echo off
setlocal
rem BICKIRON kernel build: boot sector in NASM, kernel in C.
rem Flat control flow on purpose - no parenthesised blocks, no PowerShell.
rem Every step echoes a checkpoint and its exit code, so a failure is never silent.
set "OSROOT=%~dp0"

echo [AOS] root: %OSROOT%

if not exist "%OSROOT%build"  mkdir "%OSROOT%build"
if not exist "%OSROOT%images" mkdir "%OSROOT%images"

rem ---- assembler -------------------------------------------------------
set "NASM_EXE=%OSROOT%tools\nasm\nasm.exe"
if exist "%NASM_EXE%" goto have_nasm
where nasm.exe >nul 2>nul
if errorlevel 1 goto no_nasm
set "NASM_EXE=nasm.exe"
:have_nasm

rem ---- compiler --------------------------------------------------------
set "ZIG=%OSROOT%tools\zig\zig.exe"
if not exist "%ZIG%" goto no_zig

rem AOS_SCREEN=0 builds an image that never draws a pixel. The screen is a human
rem interface, never a dependency (Decision 24): set AOS_SCREEN=0 before running
rem this file to prove the kernel does not need one.
rem The version comes from one file, so the banner cannot disagree with the tree.
set "AOSVER="
if exist "%OSROOT%VERSION" set /p AOSVER=<"%OSROOT%VERSION"
if "%AOSVER%"=="" echo [AOS] VERSION file missing - the build will say 0.0-unversioned
if not "%AOSVER%"=="" echo [AOS] version: %AOSVER%
set "VERFLAG=-DAOS_VERSION=\"%AOSVER%\""

set "SCREENFLAG=%VERFLAG%"
if "%AOS_SCREEN%"=="0" set "SCREENFLAG=%SCREENFLAG% -DAOS_SCREEN=0"
rem AOS_SELFTEST=0 builds the image a person sits in front of: the shell has no
rem idle timeout and the deliberate fault test is not compiled in (M28).
if "%AOS_SELFTEST%"=="0" set "SCREENFLAG=%SCREENFLAG% -DAOS_SELFTEST=0"
if "%AOS_SCREEN%"=="0" echo [AOS] no-screen build: nothing will be drawn, and the suite must still pass

echo [AOS] nasm: %NASM_EXE%
"%NASM_EXE%" -v
echo [AOS] nasm version exit=%errorlevel%
echo [AOS] zig : %ZIG%
"%ZIG%" version
echo [AOS] zig version exit=%errorlevel%
echo.

echo [AOS] 1/6 boot sector
"%NASM_EXE%" -f bin "%OSROOT%kernel\stage1.asm" -o "%OSROOT%build\boot.bin"
echo [AOS] stage1 exit=%errorlevel%
if errorlevel 1 goto fail

echo [AOS] 2/6 kernel entry
"%NASM_EXE%" -f elf32 "%OSROOT%kernel\entry.asm" -o "%OSROOT%build\entry.o"
echo [AOS] entry exit=%errorlevel%
if errorlevel 1 goto fail

echo [AOS] 3/6 interrupt stubs
"%NASM_EXE%" -f elf32 "%OSROOT%kernel\isr.asm" -o "%OSROOT%build\isr.o"
echo [AOS] isr exit=%errorlevel%
if errorlevel 1 goto fail

echo [AOS] 3b/6 BIOS caller (real-mode trampoline)
"%NASM_EXE%" -f elf32 "%OSROOT%kernel\bios.asm" -o "%OSROOT%build\bios.o"
echo [AOS] bios exit=%errorlevel%
if errorlevel 1 goto fail

echo [AOS] 4/6 compiling kernel.c
rem -mgeneral-regs-only keeps clang to integer registers: without it, it
rem vectorises loops into SSE (xorps/movaps), which faults before the IDT
rem exists and resets the machine.
"%ZIG%" cc -target x86-freestanding -ffreestanding -nostdlib -fno-builtin -fno-pic -fno-stack-protector -mgeneral-regs-only -mno-mmx -mno-sse -mno-sse2 -mno-avx -msoft-float -O2 %SCREENFLAG% -c "%OSROOT%kernel\kernel.c" -o "%OSROOT%build\kernel.o"
echo [AOS] compile exit=%errorlevel%
if errorlevel 1 goto fail

echo [AOS] 4b/6 compiling virtio.c
"%ZIG%" cc -target x86-freestanding -ffreestanding -nostdlib -fno-builtin -fno-pic -fno-stack-protector -mgeneral-regs-only -mno-mmx -mno-sse -mno-sse2 -mno-avx -msoft-float -O2 -c "%OSROOT%kernel\virtio.c" -o "%OSROOT%build\virtio.o"
echo [AOS] 4c/6 compiling store.c
"%ZIG%" cc -target x86-freestanding -ffreestanding -nostdlib -fno-builtin -fno-pic -fno-stack-protector -mgeneral-regs-only -mno-mmx -mno-sse -mno-sse2 -mno-avx -msoft-float -O2 -c "%OSROOT%kernel\store.c" -o "%OSROOT%build\store.o"
echo [AOS] 4d/6 compiling ahci.c (M30)
"%ZIG%" cc -target x86-freestanding -ffreestanding -nostdlib -fno-builtin -fno-pic -fno-stack-protector -mgeneral-regs-only -mno-mmx -mno-sse -mno-sse2 -mno-avx -msoft-float -O2 -c "%OSROOT%kernel\ahci.c" -o "%OSROOT%build\ahci.o"
echo [AOS] ahci exit=%errorlevel%
if errorlevel 1 goto fail
echo [AOS] 4e/6 compiling block.c (dispatcher)
"%ZIG%" cc -target x86-freestanding -ffreestanding -nostdlib -fno-builtin -fno-pic -fno-stack-protector -mgeneral-regs-only -mno-mmx -mno-sse -mno-sse2 -mno-avx -msoft-float -O2 -c "%OSROOT%kernel\block.c" -o "%OSROOT%build\block.o"
echo [AOS] block exit=%errorlevel%
if errorlevel 1 goto fail
rem The font is data, not code: 1.5 KB of pixels from tools\mkfont.py (M27).
rem It is compiled like any other object so the linker places it in .rodata with
rem everything else - a foreground image cannot read a file, so the font travels
rem inside the kernel image or not at all.
rem Input (M28): the PS/2 keyboard, merged with serial by the shell.
echo [AOS] 4g/6 compiling keyboard.c (M28)
"%ZIG%" cc -target x86-freestanding -ffreestanding -nostdlib -fno-builtin -fno-pic -fno-stack-protector -mgeneral-regs-only -mno-mmx -mno-sse -mno-sse2 -mno-avx -msoft-float -O2 -c "%OSROOT%kernel\keyboard.c" -o "%OSROOT%build\keyboard.o"
echo [AOS] keyboard exit=%errorlevel%
if errorlevel 1 goto fail

echo [AOS] 4f/6 compiling font8x16.c (generated data, M27)
"%ZIG%" cc -target x86-freestanding -ffreestanding -nostdlib -fno-builtin -fno-pic -fno-stack-protector -mgeneral-regs-only -mno-mmx -mno-sse -mno-sse2 -mno-avx -msoft-float -O2 -c "%OSROOT%kernel\font8x16.c" -o "%OSROOT%build\font.o"
echo [AOS] font exit=%errorlevel%
if errorlevel 1 goto fail

echo [AOS] 5/6 linking ELF at 0x10000
"%ZIG%" cc -target x86-freestanding -nostdlib -Wl,-T,"%OSROOT%kernel\linker.ld" -o "%OSROOT%build\kernel.elf" "%OSROOT%build\entry.o" "%OSROOT%build\isr.o" "%OSROOT%build\bios.o" "%OSROOT%build\kernel.o" "%OSROOT%build\virtio.o" "%OSROOT%build\store.o" "%OSROOT%build\ahci.o" "%OSROOT%build\block.o" "%OSROOT%build\keyboard.o" "%OSROOT%build\font.o"
echo [AOS] link exit=%errorlevel%
if errorlevel 1 goto fail

echo [AOS] 6/6 flattening to raw binary
"%ZIG%" objcopy -O binary "%OSROOT%build\kernel.elf" "%OSROOT%build\kernel.bin"
echo [AOS] objcopy exit=%errorlevel%
if errorlevel 1 goto fail

echo [AOS] packaging image
set "PYEXE=py"
where py.exe >nul 2>nul
if not errorlevel 1 goto have_py
set "PYEXE=python"
:have_py
"%PYEXE%" "%OSROOT%tools\mkimage.py" "%OSROOT%build\boot.bin" "%OSROOT%build\kernel.bin" "%OSROOT%images\anvil.img"
echo [AOS] mkimage exit=%errorlevel%
if errorlevel 1 goto fail

echo.
echo [AOS] preparing test disk
"%PYEXE%" "%OSROOT%tools\mkdisk.py" "%OSROOT%images\testdisk.img"
"%PYEXE%" "%OSROOT%tools\mkdisk.py" "%OSROOT%images\ahcitest.img"
if errorlevel 1 goto fail

echo [AOS] built images\anvil.img
exit /b 0

:no_nasm
echo [AOS] NASM missing: expected %OSROOT%tools\nasm\nasm.exe
pause
exit /b 1

:no_zig
echo [AOS] Zig missing: expected %ZIG%
echo [AOS] The portable compiler should be unpacked at tools\zig
pause
exit /b 1

:fail
echo.
echo [AOS] BUILD FAILED - see the checkpoint above
pause
exit /b 1
