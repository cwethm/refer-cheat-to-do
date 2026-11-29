<?php
declare(strict_types=1);

namespace App\Share;

class LocalShareSource implements ShareSource
{
    private string $root;

    /**
     * @param string $root Folder the share is read from.
     */
    public function __construct(string $root)
    {
        $real = realpath($root);
        if ($real === false || !is_dir($real)) {
            throw new ShareUnavailableException('The share is unavailable.');
        }
        $this->root = $real;
    }

    /**
     * @inheritDoc
     */
    public function read(string $path): ?string
    {
        $real = realpath($this->root . '/' . $path);
        if ($real === false || !is_file($real)) {
            return null;
        }
        if (!str_starts_with($real, $this->root . DIRECTORY_SEPARATOR)) {
            return null;
        }
        if (filesize($real) > self::MAX_BYTES) {
            throw new ShareUnavailableException('The share returned a file that is too large.');
        }
        $contents = file_get_contents($real);
        if ($contents === false) {
            throw new ShareUnavailableException('The share is unavailable.');
        }

        return $contents;
    }
}
