@echo off
setlocal EnableExtensions DisableDelayedExpansion

for %%I in ("%~dp0.") do set "ROOT=%%~fI"
set "ROOT_PREFIX=%ROOT%\"
set "DRY_RUN=0"
set "REMOVE_REPORTS=0"
set "REMOVE_DOCKER=0"
set "FAILED=0"

:parse_arguments
if "%~1"=="" goto check_project
if /i "%~1"=="--dry-run" (
    set "DRY_RUN=1"
    shift
    goto parse_arguments
)
if /i "%~1"=="--reports" (
    set "REMOVE_REPORTS=1"
    shift
    goto parse_arguments
)
if /i "%~1"=="--docker" (
    set "REMOVE_DOCKER=1"
    shift
    goto parse_arguments
)
if /i "%~1"=="--help" goto help
if /i "%~1"=="/?" goto help
echo Unknown option: "%~1"
exit /b 2

:check_project
if not exist "%ROOT%\src\pyproject.toml" goto wrong_project
if not exist "%ROOT%\ui\package.json" goto wrong_project
if not exist "%ROOT%\compose.yaml" goto wrong_project
set "ROOT_LENGTH=0"
set "REMAINDER=%ROOT_PREFIX%"
:count_prefix
if not defined REMAINDER goto begin_cleanup
set "REMAINDER=%REMAINDER:~1%"
set /a ROOT_LENGTH+=1 >nul
goto count_prefix

:begin_cleanup
echo Project: "%ROOT%"
if "%DRY_RUN%"=="1" echo Dry run: nothing will be deleted or stopped.
if "%REMOVE_DOCKER%"=="1" (
    call :clean_docker
    if errorlevel 1 exit /b 1
)

rem Root caches; the source walker handles all pytest caches under src and ui.
for %%D in (.pytest_cache tests\.pytest_cache) do (
    for %%I in ("%ROOT%\%%D") do set "CANDIDATE=%%~fI"
    call :remove_directory
)

rem Fixed generated directories only. Dependencies are recreated by uv/npm.
for %%D in (
    .runtime .venv node_modules .npm-cache .cache
    .ruff_cache .mypy_cache .pytype .hypothesis .tox .nox htmlcov
    src\.venv src\.cache src\.ruff_cache src\.mypy_cache
    src\.hypothesis src\.tox src\.nox src\htmlcov
    ui\node_modules ui\dist ui\.cache ui\.vite ui\.vite-temp
    ui\.parcel-cache ui\.turbo ui\coverage
) do (
    for %%I in ("%ROOT%\%%D") do set "CANDIDATE=%%~fI"
    call :remove_directory
)

rem Python bytecode and tool caches nested in application source and tests.
for %%D in (src ui) do (
    for %%I in ("%ROOT%\%%D") do set "CANDIDATE=%%~fI"
    call :walk_source
)

rem Known generated files at the project/application roots.
for %%D in ("%ROOT%" "%ROOT%\src" "%ROOT%\ui") do (
    for %%F in (
        "%%~fD\*.pyc" "%%~fD\*.pyo"
        "%%~fD\.coverage" "%%~fD\.coverage.*" "%%~fD\coverage.xml"
        "%%~fD\pytestdebug.log" "%%~fD\npm-debug.log" "%%~fD\npm-debug.log.*"
        "%%~fD\yarn-debug.log" "%%~fD\yarn-error.log" "%%~fD\pnpm-debug.log"
    ) do (
        set "CANDIDATE=%%~fF"
        call :remove_file
    )
)

if "%REMOVE_REPORTS%"=="1" (
    set "CANDIDATE=%ROOT%\outputs"
    call :remove_directory
)

if "%FAILED%"=="1" (
    echo Cleanup incomplete: some paths were linked, locked, or inaccessible.
    exit /b 1
)
if "%DRY_RUN%"=="1" (
    echo Dry run complete.
) else (
    echo Cleanup complete.
)
if "%REMOVE_REPORTS%"=="0" echo Saved Excel reports were kept.
exit /b 0

:walk_source
if not exist "%CANDIDATE%\." exit /b 0
call :validate_target
if errorlevel 1 (
    set "FAILED=1"
    exit /b 0
)
set "WALK_DIR=%CANDIDATE%"
for %%F in ("%WALK_DIR%\*.pyc" "%WALK_DIR%\*.pyo") do (
    set "CANDIDATE=%%~fF"
    call :remove_file
)
for /d %%D in ("%WALK_DIR%\*") do (
    set "CANDIDATE=%%~fD"
    set "ENTRY_NAME=%%~nxD"
    call :visit_source_directory
)
exit /b 0

:visit_source_directory
rem Do not scan dependencies, Git metadata, or failed-to-delete environments.
for %%N in (.git .venv node_modules .runtime dist) do if /i "%ENTRY_NAME%"=="%%N" exit /b 0
for %%N in (__pycache__ .pytest_cache .ruff_cache .mypy_cache .cache .vite .vite-temp .parcel-cache .turbo) do if /i "%ENTRY_NAME%"=="%%N" (
    call :remove_directory
    exit /b 0
)
call :walk_source
exit /b 0

:validate_target
rem Check the normalized absolute path before every deletion. Delayed expansion
rem is limited to this check so literal exclamation marks in paths are retained.
setlocal EnableDelayedExpansion
if /i not "!CANDIDATE:~0,%ROOT_LENGTH%!"=="!ROOT_PREFIX!" (
    echo Refusing path outside the project: "!CANDIDATE!"
    endlocal
    exit /b 1
)
endlocal
set "CHECK_PATH=%CANDIDATE%"
:check_ancestor
for %%I in ("%CHECK_PATH%") do set "ATTRIBUTES=%%~aI"
set "WITHOUT_LINK=%ATTRIBUTES:l=%"
set "WITHOUT_LINK=%WITHOUT_LINK:L=%"
if not "%WITHOUT_LINK%"=="%ATTRIBUTES%" (
    echo Skipping linked path: "%CANDIDATE%"
    exit /b 1
)
if /i "%CHECK_PATH%"=="%ROOT%" exit /b 0
for %%I in ("%CHECK_PATH%\..") do set "PARENT_PATH=%%~fI"
if /i "%PARENT_PATH%"=="%CHECK_PATH%" exit /b 1
set "CHECK_PATH=%PARENT_PATH%"
goto check_ancestor

:remove_directory
if not exist "%CANDIDATE%\." exit /b 0
for %%I in ("%CANDIDATE%") do set "TARGET_ATTRIBUTES=%%~aI"
if /i not "%TARGET_ATTRIBUTES:~0,1%"=="d" exit /b 0
call :validate_target
if errorlevel 1 (
    set "FAILED=1"
    exit /b 0
)
if "%DRY_RUN%"=="1" (
    echo [directory] "%CANDIDATE%"
    exit /b 0
)
echo Removing directory: "%CANDIDATE%"
rd /s /q "%CANDIDATE%"
if exist "%CANDIDATE%\." (
    echo Could not remove directory: "%CANDIDATE%"
    echo See the Windows error above for the cause.
    set "FAILED=1"
)
exit /b 0

:remove_file
if not exist "%CANDIDATE%" exit /b 0
for %%I in ("%CANDIDATE%") do set "TARGET_ATTRIBUTES=%%~aI"
if /i "%TARGET_ATTRIBUTES:~0,1%"=="d" exit /b 0
call :validate_target
if errorlevel 1 (
    set "FAILED=1"
    exit /b 0
)
if "%DRY_RUN%"=="1" (
    echo [file] "%CANDIDATE%"
    exit /b 0
)
echo Removing file: "%CANDIDATE%"
del /f /q "%CANDIDATE%"
if exist "%CANDIDATE%" (
    echo Could not remove file: "%CANDIDATE%"
    echo See the Windows error above for the cause.
    set "FAILED=1"
)
exit /b 0

:clean_docker
if "%DRY_RUN%"=="1" (
    echo [docker] Remove this project's Compose containers, network, and local images.
    exit /b 0
)
where docker >nul 2>nul
if errorlevel 1 (
    echo Docker is unavailable. No cleanup has been performed.
    exit /b 1
)
docker compose --file "%ROOT%\compose.yaml" --project-directory "%ROOT%" down --rmi local --remove-orphans
if errorlevel 1 (
    echo Docker cleanup failed. Local files have not been removed.
    exit /b 1
)
exit /b 0

:wrong_project
echo Refusing cleanup: src\pyproject.toml, ui\package.json, and compose.yaml must exist beside this script.
exit /b 2

:help
echo Usage: cleanup.bat [--dry-run] [--reports] [--docker]
echo.
echo Default: delete local caches, Python environments, node_modules, UI builds,
echo          coverage files, tool logs, and the generated .runtime directory.
echo --dry-run  List cleanup targets without changing files or Docker.
echo --reports  Also delete outputs, including saved Excel reports.
echo --docker   Also stop/remove this Compose project's containers and local images.
echo Source, Git, .env, lockfiles, inputs, and rules are always preserved.
exit /b 0
