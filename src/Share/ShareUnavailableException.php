<?php
declare(strict_types=1);

namespace App\Share;

use RuntimeException;

/**
 * The share could not be read. The message is safe to show to the user.
 */
class ShareUnavailableException extends RuntimeException
{
}
