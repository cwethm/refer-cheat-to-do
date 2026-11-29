<?php
declare(strict_types=1);

namespace App\Share;

/**
 * The only way the viewer writes to the share: a new file in `jobs/`.
 */
interface ShareSink
{
    /**
     * Names of the files in `jobs/`.
     *
     * @return list<string>
     * @throws \App\Share\ShareUnavailableException When the share cannot be read.
     */
    public function listJobs(): array;

    /**
     * Create `jobs/<name>` only if it does not exist. Returns false when the name is taken.
     *
     * @param string $name File name, `j-NNNN.md`.
     * @param string $contents Complete file contents.
     * @throws \App\Share\ShareUnavailableException When the share refuses or cannot take the write.
     */
    public function createJob(string $name, string $contents): bool;
}
