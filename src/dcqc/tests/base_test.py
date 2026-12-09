from __future__ import annotations

import json
import shlex
from abc import ABC, abstractmethod
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import InitVar, dataclass
from enum import Enum
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar, Generic, Optional, TypeVar, get_args, get_origin

from dcqc.mixins import SerializableMixin, SerializedObject, SubclassRegistryMixin
from dcqc.target import BaseTarget

Target = TypeVar("Target", bound=BaseTarget)

NOT_A_JSON_OBJECT_REASON = "Tool wrote output that is not a JSON object"


class TestStatus(Enum):
    """Enum for test statuses."""

    NONE = "pending"
    FAIL = "failed"
    PASS = "passed"
    SKIP = "skipped"
    ERROR = "error"


class TestTier(Enum):
    """Enum for test tiers."""

    FILE_INTEGRITY = 1
    INTERNAL_CONFORMANCE = 2
    EXTERNAL_CONFORMANCE = 3
    SUBJECTIVE_CONFORMANCE = 4


def get_target_type_argument(cls: type) -> Optional[type[BaseTarget]]:
    """Get the target class that a test class gives as the type argument of a base.

    BaseTest is generic in Target. A subclass gives its target class one
    time, as the type argument of its base class, for example
    InternalBaseTest[SingleTarget]. Base classes are evaluated when the
    class is defined, so this works on every supported Python version,
    with no eval.

    Only the bases in the class statement of cls are read, not the bases
    of its parents. Only a base whose origin is a subclass of BaseTest is
    read, so an unrelated generic base, for example SomeMixin[int], is
    ignored. A base whose type argument is still a TypeVar, for example
    InternalBaseTest[Target], is ignored too.

    Args:
        cls: The new class, from BaseTest.__init_subclass__.

    Raises:
        TypeError: If the type argument is not a BaseTarget subclass, for
            example a Union, or if more than one base gives a target class.

    Returns:
        The target class, or None if cls gives no type argument. Then the
        caller keeps the target_cls that cls inherits from its parent.
    """
    target_classes: list[type[BaseTarget]] = []
    for base in cls.__dict__.get("__orig_bases__", ()):
        origin = get_origin(base)
        if not (isinstance(origin, type) and issubclass(origin, BaseTest)):
            continue
        args = get_args(base)
        if not args or isinstance(args[0], TypeVar):
            continue
        target_cls = args[0]
        if not (isinstance(target_cls, type) and issubclass(target_cls, BaseTarget)):
            message = (
                f"{cls.__name__} must give a BaseTarget subclass as the "
                f"target type, not {target_cls!r}."
            )
            raise TypeError(message)
        target_classes.append(target_cls)
    if len(target_classes) > 1:
        names = [target_cls.__name__ for target_cls in target_classes]
        message = f"{cls.__name__} must give one target type, not {names}."
        raise TypeError(message)
    return target_classes[0] if target_classes else None


# TODO: Look into the @typing.final decorator
class BaseTest(SerializableMixin, SubclassRegistryMixin, ABC, Generic[Target]):
    """Abstract base class for QC tests.

    Args:
        target: Single- or multi-file target.
        skip: Whether to skip this test, resulting
            in ``TestStatus.SKIP`` as status.
            Defaults to False.

    Raises:
        ValueError: If the test expects a single file and
            the given target features multiple files.
    """

    # Class attributes
    tier: TestTier
    target_cls: ClassVar[type[BaseTarget]] = BaseTarget
    is_external_test: bool = False

    # Instance attributes
    type: str
    target: Target
    status_reason: str = ""
    metrics: dict[str, Any]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Set target_cls from the type argument of the base class.

        A test gives its target class one time, as the type argument of
        its base class, for example InternalBaseTest[SingleTarget]. Then
        mypy and target_cls get the same class. A test that does not give
        a type argument inherits target_cls from its parent.

        If the check fails, the class is removed from the registry before
        the error is raised, so that get_subclass_by_name cannot return it.

        Raises:
            TypeError: If the type argument is not a BaseTarget subclass.
        """
        super().__init_subclass__(**kwargs)
        try:
            target_cls = get_target_type_argument(cls)
        except TypeError:
            cls.mark_registration_failed()
            raise
        if target_cls is not None:
            cls.target_cls = target_cls

    def __init__(self, target: Target, skip: bool = False):
        self.type = self.__class__.__name__
        self.target = target
        self._status = TestStatus.SKIP if skip else TestStatus.NONE
        self.metrics = {}

    def skip(self) -> None:
        """Force the test to be skipped."""
        self._status = TestStatus.SKIP

    def get_status(self, compute_ok: bool = True) -> TestStatus:
        """Compute (if applicable) and return the test status."""
        if self._status == TestStatus.NONE and compute_ok:
            self._status = self.compute_status()
        return self._status

    @abstractmethod
    def compute_status(self) -> TestStatus:
        """Compute the status of the test."""

    def to_dict(self) -> SerializedObject:
        test_dict = {
            "type": self.type,
            "tier": self.tier.value,
            "is_external_test": self.is_external_test,
            "status": self._status.value,
            "status_reason": self.status_reason,
            "metrics": self.metrics,
            "target": self.target.to_dict(),
        }
        return test_dict

    @classmethod
    def from_dict(cls, dictionary: SerializedObject) -> BaseTest:
        """Deserialize a dictionary into a test.

        Args:
            dictionary: A serialized test object.

        Returns:
            The reconstructed test object.
        """
        test_cls_name = dictionary.pop("type")
        test_cls = BaseTest.get_subclass_by_name(test_cls_name)

        target_dict = dictionary["target"]
        target = BaseTarget.from_dict(target_dict)

        test = test_cls(target)

        status = TestStatus(dictionary["status"])
        test._status = status
        test.status_reason = dictionary["status_reason"]
        # Tests serialized before metrics were added do not have this key
        test.metrics = dictionary.get("metrics", {})

        return test

    def import_module(self, name: str) -> ModuleType:
        """Import an optional dependency at run time.

        Use this instead of a top-level import for any package that is only
        installed by an extra. A top-level import would break the whole dcqc
        package for a user with the base install, because dcqc.tests imports
        every test module to register it.

        Args:
            name: Name of the module to import.

        Returns:
            The imported module.

        Raises:
            ModuleNotFoundError: If the module is not installed. The message
                names this test and tells the user to re-install dcqc with
                the all extra.
        """
        try:
            module = import_module(name)
        except ModuleNotFoundError:
            message = (
                f"{self.type} cannot be computed without the '{name}' package. "
                "Re-install `dcqc` with the `all` extra: pip install dcqc[all]."
            )
            raise ModuleNotFoundError(message)
        return module

    @classmethod
    def get_base_class(cls):
        """Retrieve base class."""
        return BaseTest


@dataclass
class Process(SerializableMixin):
    """Class for composing external processes"""

    container: str
    command_args: InitVar[Sequence[str]]
    cpus: int = 1
    memory: int = 2  # In GB

    _serialized_properties = ["command"]

    def __post_init__(self, command_args: Sequence[str]):
        self._command_args = command_args

    @property
    def command(self) -> str:
        args_strings = [str(arg) for arg in self._command_args]
        return " ".join(args_strings)

    @classmethod
    def from_dict(cls, dictionary: SerializedObject) -> Process:
        """Deserialize a dictionary into a process.

        Args:
            dictionary: A serialized proces object.

        Returns:
            The reconstructed process object.
        """
        dictionary = deepcopy(dictionary)
        command = dictionary.pop("command")
        command_args = shlex.split(command)
        dictionary["command_args"] = command_args
        process = cls(**dictionary)
        return process


class ExternalTestMixin(BaseTest[Target]):
    """Class Mixin for external tests."""

    # Class attributes
    is_external_test = True

    # Instance attributes
    pass_code: int
    fail_code: int
    failure_reason_location: str

    # Set this in a test whose container writes one JSON object to stdout.
    # The base compute_status() then saves that object in self.metrics under
    # this key. If it is None, the test does not read metrics.
    metrics_key: ClassVar[Optional[str]] = None

    # Class constants
    STDOUT_PATH: ClassVar[Path]
    STDOUT_PATH = Path("std_out.txt")
    STDERR_PATH: ClassVar[Path]
    STDERR_PATH = Path("std_err.txt")
    EXITCODE_PATH: ClassVar[Path]
    EXITCODE_PATH = Path("exit_code.txt")

    def compute_status(self) -> TestStatus:
        """Compute the status of the test.

        If metrics_key is set, also save the JSON object on stdout in
        self.metrics under that key.
        """
        outputs = self._find_process_outputs()
        status = self._interpret_process_outputs(outputs)
        if self.metrics_key is None:
            return status
        return self._read_json_metrics(outputs, status, self.metrics_key)

    @abstractmethod
    def generate_process(self) -> Process:
        """Generate the process that needs to be run."""

    @classmethod
    def _find_process_outputs(
        cls, search_dir: Optional[Path] = None
    ) -> dict[str, Path]:
        """Locate the output files from the executed process."""
        search_dir = search_dir or Path(".")
        outputs = {
            "std_out": search_dir / cls.STDOUT_PATH,
            "std_err": search_dir / cls.STDERR_PATH,
            "exit_code": search_dir / cls.EXITCODE_PATH,
        }

        for path in outputs.values():
            if not path.exists():
                message = f"Expected process output ({path}) does not exist."
                raise FileNotFoundError(message)

        return outputs

    def _interpret_process_outputs(self, outputs: dict[str, Path]) -> TestStatus:
        """Interpret the process output files to yield a test status."""
        exit_code = int(outputs["exit_code"].read_text().strip())

        if exit_code == self.pass_code:
            status = TestStatus.PASS
        elif exit_code == self.fail_code:
            status = TestStatus.FAIL
            self.status_reason = outputs[self.failure_reason_location].read_text()
        else:
            status = TestStatus.ERROR
            self.status_reason = outputs["std_err"].read_text()
        return status

    def _read_json_metrics(
        self, outputs: dict[str, Path], status: TestStatus, key: str
    ) -> TestStatus:
        """Load the JSON object on stdout, and save it in self.metrics.

        The metrics are read only for a test that passed or failed, because
        after an error stdout can hold partial output. Empty stdout or an
        empty JSON object gives no metrics. Stdout that is not one JSON object
        changes the status to error, and stderr is kept in status_reason.

        Args:
            outputs: The process output files, from _find_process_outputs().
            status: The status from _interpret_process_outputs().
            key: The key in self.metrics for the JSON object.

        Returns:
            The status of the test. It is error if stdout is not one JSON
            object, and the status that was given in all other cases.
        """
        if status not in (TestStatus.PASS, TestStatus.FAIL):
            return status

        text = outputs["std_out"].read_text().strip()
        if not text:
            return status
        try:
            metrics = json.loads(text)
        except json.JSONDecodeError:
            metrics = None
        if not isinstance(metrics, dict):
            std_err = outputs["std_err"].read_text()
            reason = NOT_A_JSON_OBJECT_REASON
            self.status_reason = f"{reason}\n{std_err}" if std_err else reason
            return TestStatus.ERROR
        if metrics:
            self.metrics[key] = metrics
        return status

    # TODO: Include process in serialized test dictionary
    # def to_dict(self):
    #     dictionary = super(ExternalTestMixin, self).to_dict()
    #     process = self.generate_process()
    #     dictionary["process"] = process.to_dict()
    #     return dictionary


class InternalBaseTest(BaseTest[Target]):
    """Base class for all internal tests."""


class ExternalBaseTest(ExternalTestMixin[Target]):
    """Base class for all external tests."""
