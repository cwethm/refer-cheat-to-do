<?php
declare(strict_types=1);

namespace App\Share;

interface ShareSource
{
    public const MAX_BYTES = 1048576;

    /**
     * Read a file by share-relative path. Returns null when it does not exist.
     *
     * @throws \App\Share\ShareUnavailableException When the share cannot be read.
     */
    public function read(string $path): ?string;
}
