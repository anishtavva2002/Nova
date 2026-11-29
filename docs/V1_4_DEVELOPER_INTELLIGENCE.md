# Nova v1.4 — Developer Intelligence

Nova v1.4 adds local repository understanding without importing or executing project source during indexing.

## Commands

    inspect project <directory>
    index project <directory>
    explain project <directory>
    find symbol <PythonSymbol> in <directory>
    run tests <directory>
    approve run tests <directory>

## Repository indexing

- Scans Python source files only; does not import modules or execute project code.
- Skips Git metadata, virtual environments, dependency folders, hidden directories and common build/cache folders.
- Limits scans to 500 Python files and skips individual files larger than 1 MB.
- Uses Python's AST to discover classes, functions, async functions, methods and source line numbers.
- Reports parse/size issues without aborting the entire scan.
- Does not persist source code or create index files.

## Static architecture overview

The explanation command infers a high-level overview from project markers, Python module names, entrypoint candidates and AST symbols. It is a static heuristic, not an LLM-generated code review or a guarantee of runtime behavior.

## Test execution and approval

`run tests <directory>` only previews the fixed command `python -m pytest -q`. It does not run code.

After reviewing the repository, explicitly enter:

    approve run tests <directory>

Nova then executes only the fixed pytest command using the current Python interpreter, with `shell=False`, the project directory as working directory, a 60-second timeout and bounded captured output. Test suites are arbitrary project code and may perform side effects; approval should be given only for repositories you trust. The process-execution capability is not granted by default, so deployments can disable test execution by policy.

Nova does not accept arbitrary shell commands, test arguments, scripts or file modifications through this feature.
