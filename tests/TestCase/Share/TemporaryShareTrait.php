<?php
declare(strict_types=1);

namespace App\Test\TestCase\Share;

use FilesystemIterator;
use RecursiveDirectoryIterator;
use RecursiveIteratorIterator;

/**
 * A throwaway copy of the sample share, so tests that write jobs never touch `samples/`.
 */
trait TemporaryShareTrait
{
    /**
     * @var list<string>
     */
    private array $temporaryShares = [];

    protected function tearDown(): void
    {
        foreach ($this->temporaryShares as $path) {
            $this->removeTree($path);
        }
        $this->temporaryShares = [];
        parent::tearDown();
    }

    /**
     * Copy `samples/RCT-test` and return the copy's path.
     */
    protected function copyShare(): string
    {
        $target = TMP . 'tests' . DS . 'share-' . bin2hex(random_bytes(6));
        $source = ROOT . '/samples/RCT-test';
        mkdir($target, 0775, true);
        $this->temporaryShares[] = $target;

        $items = new RecursiveIteratorIterator(
            new RecursiveDirectoryIterator($source, FilesystemIterator::SKIP_DOTS),
            RecursiveIteratorIterator::SELF_FIRST,
        );
        foreach ($items as $item) {
            $destination = $target . '/' . substr($item->getPathname(), strlen($source) + 1);
            $item->isDir() ? mkdir($destination, 0775, true) : copy($item->getPathname(), $destination);
        }

        return $target;
    }

    /**
     * Add a pending proposal to the copy's index.
     */
    protected function addPendingProposal(string $root, string $id = 'p-0002'): void
    {
        $index = json_decode((string)file_get_contents($root . '/index.json'), true);
        $index['proposals'][] = [
            'id' => $id,
            'type' => 'proposal',
            'path' => 'proposals/' . $id . '-pending.md',
            'status' => 'pending',
            'operation' => 'append',
            'target_id' => 'th-0001',
            'created' => '2026-11-29T09:00:00+00:00',
            'tags' => [],
        ];
        file_put_contents($root . '/index.json', json_encode($index, JSON_PRETTY_PRINT));
    }

    /**
     * Names of the files in the copy's `jobs/` folder, sorted.
     *
     * @return list<string>
     */
    protected function jobFiles(string $root): array
    {
        $names = array_values(array_diff((array)scandir($root . '/jobs'), ['.', '..']));
        sort($names);

        return $names;
    }

    private function removeTree(string $path): void
    {
        if (!is_dir($path)) {
            return;
        }
        $items = new RecursiveIteratorIterator(
            new RecursiveDirectoryIterator($path, FilesystemIterator::SKIP_DOTS),
            RecursiveIteratorIterator::CHILD_FIRST,
        );
        foreach ($items as $item) {
            $item->isDir() ? rmdir($item->getPathname()) : unlink($item->getPathname());
        }
        rmdir($path);
    }
}
