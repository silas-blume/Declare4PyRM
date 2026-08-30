from setuptools import setup, find_packages
import codecs
import os

here = os.path.abspath(os.path.dirname(__file__))

with codecs.open(os.path.join(here, "README.md"), encoding="utf-8") as fh:
    long_description = "\\n" + fh.read()

setup(
    name="declare4py-rm",
    author="Ivan Donadello, Fabrizio Maria Maggi, Francesco Riva",
    author_email="donadelloivan@gmail.com, maggi@inf.unibz.it, Francesco.Riva@unibz.it",
    description="Declarative process mining with MP-Declare runtime monitoring.",
    url="https://github.com/silas-blume/Declare4PyRM",
    long_description_content_type="text/markdown",
    long_description=long_description,
    packages=find_packages(include=['Declare4Py*']),
    include_package_data=True,
    install_requires=[
        'numpy', 'pandas >= 1.3.4', 'pm4py >= 2.5.1', 'matplotlib', 'boolean.py',
        'clingo >= 5.6.2', 'logaut', 'ltlf2dfa == 1.0.2', 'mlxtend >= 0.20.0',
        'packaging', 'z3-solver >= 4.12.2',
    ],
    keywords=['python', 'bpm', 'declare', 'process-mining', 'rule-mining', 'business-process-management', 'declarative-process-models'],
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Intended Audience :: Developers",
        "Intended Audience :: Information Technology",
        "Intended Audience :: Science/Research",
        "Programming Language :: Python :: 3",
        "Natural Language :: English",
        "Operating System :: Unix",
        "Operating System :: MacOS :: MacOS X",
        "Operating System :: Microsoft :: Windows"
    ]
)
